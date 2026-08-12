"""
sql_server.py - SQL 执行 MCP Server

暴露 SQL 安全校验 + 只读执行工具，供 agent 通过 MCP 协议消费。
职责边界：
- 白名单校验（只允许 SELECT/WITH/EXPLAIN）
- 只读执行查询并返回结果
- 不含表元数据（那是 metadata_server 的职责）

用法:
    cd risk-agent-demo-v2
    .venv/Scripts/python mcp_server/sql_server.py
"""
import sys
import os
import json

# 重要(必须在任何 import 之前): MCP stdio 通道只允许 stdout 输出 JSON-RPC。
# 本项目 logging 的 StreamHandler 默认写 stdout，import agent 包即输出日志，
# 混入 stdout 会破坏 MCP 协议（UnicodeDecodeError）。
# 解决: 启动时把 sys.stdout 重定向到 stderr——MCP 库在初始化时读取原始 stdout
# 描述符，不受此替换影响；所有业务 print/日志安全落到 stderr。
sys.stdout = sys.stderr

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from dotenv import load_dotenv
load_dotenv()

from mcp.server.fastmcp import FastMCP
# 别名导入避免与下方 @mcp.tool() 的 validate_sql 同名冲突（否则函数体递归调用自身）
from agent.sql_safety import validate_sql as _validate_sql
from agent.db_pool import get_pool

mcp = FastMCP("risk-sql")


def _serialize_row(row: dict) -> dict:
    """把查询结果行序列化为 JSON 安全类型（Decimal/datetime → 原生类型）"""
    clean = {}
    for k, v in row.items():
        if hasattr(v, "__float__") and not isinstance(v, bool):
            clean[k] = float(v)
        elif hasattr(v, "isoformat"):
            clean[k] = v.isoformat()
        else:
            clean[k] = v
    return clean


@mcp.tool()
def sql_check(sql: str) -> str:
    """校验 SQL 是否为安全的只读查询（SELECT/WITH/EXPLAIN 白名单）

    Args:
        sql: 待校验的 SQL

    Returns:
        JSON: {"valid": bool, "reason": str}
    """
    valid, reason = _validate_sql(sql)
    return json.dumps({"valid": valid, "reason": reason}, ensure_ascii=False)


@mcp.tool()
def sql_query(sql: str, limit: int = 50) -> str:
    """执行只读 SQL 查询并返回结果（内置白名单校验，危险操作会被拒绝）

    Args:
        sql: SELECT/WITH/EXPLAIN 开头的只读 SQL
        limit: 返回行数上限（默认 50，防大结果集）

    Returns:
        JSON: {"success": bool, "data": [...], "error": str}
    """
    # 白名单校验（与 agent 内部 execute_query_node 同源）
    valid, reason = _validate_sql(sql)
    if not valid:
        return json.dumps(
            {"success": False, "data": [], "error": f"SQL安全校验失败: {reason}"},
            ensure_ascii=False,
        )

    try:
        conn = get_pool().get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(sql)
            rows = cursor.fetchmany(limit)
            data = [_serialize_row(r) for r in rows]
        finally:
            get_pool().return_connection(conn)
        return json.dumps({"success": True, "data": data, "error": None}, ensure_ascii=False)
    except Exception as e:
        return json.dumps(
            {"success": False, "data": [], "error": f"SQL执行错误: {e}"},
            ensure_ascii=False,
        )


if __name__ == "__main__":
    # 重要: MCP stdio 通道只允许 stdout 输出 JSON-RPC。
    # 项目内 print 混入 stdout 会破坏协议；把 sys.stdout 重定向到 stderr，
    # MCP 库持有原始 stdout 描述符不受影响，业务 print 安全落到 stderr。
    import sys as _sys
    _sys.stdout = _sys.stderr

    import argparse
    _parser = argparse.ArgumentParser(description="sql MCP server")
    _parser.add_argument("--http", action="store_true", help="以 HTTP transport 启动（默认 stdio）")
    _parser.add_argument("--port", type=int, default=9101, help="HTTP 端口（--http 时生效）")
    _args = _parser.parse_args()

    if _args.http:
        print(f"🚀 sql_server (MCP/HTTP) 启动: http://0.0.0.0:{_args.port}/mcp", file=_sys.stderr)
        mcp.settings.host = "0.0.0.0"
        mcp.settings.port = _args.port
        mcp.run(transport="streamable-http")
    else:
        print("🚀 sql_server (MCP/stdio) 启动中...", file=_sys.stderr)
        mcp.run()
