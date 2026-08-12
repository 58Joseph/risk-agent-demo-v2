"""SQL 安全校验模块（独立，避免 MCP server 加载重量级依赖）

把 _validate_sql 从 nodes.py 抽出：
- nodes.py 原本 import 链会触发 embedding 模型加载（~22s），
  MCP server 只需校验 SQL，不应背这个成本
- 这里只依赖标准库 re，任何进程都能秒级 import
"""
import re


def validate_sql(sql: str) -> tuple[bool, str]:
    """SQL 安全校验：只允许 SELECT/WITH/EXPLAIN 只读操作"""
    if not sql or not sql.strip():
        return False, "SQL 为空"

    # 去除注释和首尾空白
    cleaned = re.sub(r'--.*$', '', sql, flags=re.MULTILINE)
    cleaned = re.sub(r'/\*.*?\*/', '', cleaned, flags=re.DOTALL)
    cleaned = cleaned.strip().upper()

    # 危险操作关键词（必须完整匹配，避免误判列名中包含这些词）
    dangerous = [
        r'\bINSERT\b', r'\bUPDATE\b', r'\bDELETE\b', r'\bDROP\b',
        r'\bALTER\b', r'\bTRUNCATE\b', r'\bCREATE\b', r'\bRENAME\b',
        r'\bREPLACE\b', r'\bGRANT\b', r'\bREVOKE\b', r'\bLOAD\b',
        r'\bINTO\s+(OUTFILE|DUMPFILE)\b', r'\bEXEC\b', r'\bEXECUTE\b',
    ]
    for pattern in dangerous:
        if re.search(pattern, cleaned):
            return False, f"SQL 包含禁止操作: {re.search(pattern, cleaned).group()}"

    # 只允许 SELECT / WITH (CTE) / EXPLAIN
    allowed = cleaned.startswith('SELECT') or cleaned.startswith('WITH') or cleaned.startswith('EXPLAIN')
    if not allowed:
        return False, "SQL 必须以 SELECT/WITH/EXPLAIN 开头，仅允许只读查询"
    return True, "OK"


# 兼容旧引用（nodes.py 内部仍用 _validate_sql 名字）
_validate_sql = validate_sql
