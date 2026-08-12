"""
metadata_server.py - 表元数据 MCP Server

暴露风控表结构的检索/查询工具，供 agent 通过 MCP 协议消费。
职责边界：
- 只读元数据（表选择、schema、join_keys）
- 不含 SQL 执行（那是 sql_server 的职责）

用法:
    cd risk-agent-demo-v2
    .venv/Scripts/python mcp_server/metadata_server.py

    # 或以 stdio 方式启动（被 MCP client 连接）:
    .venv/Scripts/python -m mcp_server.metadata_server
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
from agent.table_index import (
    rule_search_tables,
    bm25_search_tables,
    rrf_fusion,
    get_all_table_schemas,
)
from agent.db_pool import get_pool

# 创建 MCP server（名字会出现在工具前缀中，如 metadata_search_tables）
mcp = FastMCP("risk-metadata")


def _light_select(query: str, top_k: int = 3) -> list[str]:
    """轻量表选择：规则 + BM25 + RRF（不触发 embedding 加载）

    为什么不用 agent.table_index.select_tables?
    它内部调用向量检索，首次会加载 28s 的 embedding 模型——
    MCP stdio 子进程会因此超时断开。10 表场景下规则+BM25 足够。
    """
    rule = rule_search_tables(query)
    bm25 = bm25_search_tables(query, top_k + 1)
    fused = rrf_fusion([rule, bm25], top_k=top_k + 2, min_ratio=0.5)
    if not fused:
        return [s["table_name"] for s in get_all_table_schemas()][:top_k]
    return fused[:top_k]


@mcp.tool()
def search_tables(query: str, top_k: int = 3) -> str:
    """检索与自然语言查询相关的数据库表（规则+BM25 混合检索）

    Args:
        query: 用户自然语言问题，如 "上月欺诈交易有多少笔"
        top_k: 返回的候选表数量上限

    Returns:
        JSON 字符串：选中的表名列表
    """
    tables = _light_select(query, top_k=top_k)
    return json.dumps({"tables": tables}, ensure_ascii=False)


@mcp.tool()
def get_schema(query: str, top_k: int = 3) -> str:
    """获取与查询相关的表 schema（列描述），用于 SQL 生成

    Args:
        query: 用户自然语言问题
        top_k: 候选表数量上限

    Returns:
        JSON 字符串：{表名: 列描述}
    """
    tables = _light_select(query, top_k=top_k)
    conn = get_pool().get_connection()
    try:
        cursor = conn.cursor()
        placeholders = ",".join(["%s"] * len(tables))
        cursor.execute(
            f"SELECT table_name, columns_desc FROM table_catalog WHERE table_name IN ({placeholders})",
            tables,
        )
        schemas = {r["table_name"]: r["columns_desc"] for r in cursor.fetchall()}
    finally:
        get_pool().return_connection(conn)
    return json.dumps(schemas, ensure_ascii=False)


@mcp.tool()
def get_join_keys(query: str, top_k: int = 3) -> str:
    """获取与查询相关的表间关联关系（join_keys），用于多表 JOIN

    Args:
        query: 用户自然语言问题
        top_k: 候选表数量上限

    Returns:
        JSON 字符串：{表名: join_keys 描述}
    """
    tables = _light_select(query, top_k=top_k)
    conn = get_pool().get_connection()
    try:
        cursor = conn.cursor()
        placeholders = ",".join(["%s"] * len(tables))
        cursor.execute(
            f"SELECT table_name, join_keys FROM table_catalog WHERE table_name IN ({placeholders})",
            tables,
        )
        join_keys = {r["table_name"]: (r["join_keys"] or "") for r in cursor.fetchall()}
    finally:
        get_pool().return_connection(conn)
    return json.dumps(join_keys, ensure_ascii=False)


@mcp.tool()
def list_all_tables() -> str:
    """列出数据库所有表及其业务域/用途（元数据总览）"""
    schemas = get_all_table_schemas()
    result = {
        s["table_name"]: {
            "business_domain": s["business_domain"],
            "usage_example": s["usage_example"],
        }
        for s in schemas
    }
    return json.dumps(result, ensure_ascii=False)


if __name__ == "__main__":
    # 重要: MCP stdio 通道只允许 stdout 输出 JSON-RPC。
    # 项目内 print（如表选择日志）混入 stdout 会破坏协议（UnicodeDecodeError）。
    # 解决: 把 sys.stdout 重定向到 stderr——MCP 库持有的是原始 stdout 文件描述符，
    # 不受影响；所有业务 print 则安全落到 stderr。
    import sys as _sys
    _sys.stdout = _sys.stderr

    import argparse
    _parser = argparse.ArgumentParser(description="metadata MCP server")
    _parser.add_argument("--http", action="store_true", help="以 HTTP transport 启动（默认 stdio）")
    _parser.add_argument("--port", type=int, default=9100, help="HTTP 端口（--http 时生效）")
    _args = _parser.parse_args()

    if _args.http:
        print(f"🚀 metadata_server (MCP/HTTP) 启动: http://0.0.0.0:{_args.port}/mcp", file=_sys.stderr)
        mcp.settings.host = "0.0.0.0"
        mcp.settings.port = _args.port
        mcp.run(transport="streamable-http")
    else:
        print("🚀 metadata_server (MCP/stdio) 启动中...", file=_sys.stderr)
        mcp.run()
