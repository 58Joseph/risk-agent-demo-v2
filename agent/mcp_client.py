"""
agent/mcp_client.py - MCP 工具客户端包装

让 agent 节点通过 MCP 协议调用表选择/SQL 执行，而不是直接 import 内部函数。
验证"工具和 agent 解耦"：agent 只依赖 MCP 工具契约，不依赖内部实现。

设计：
- 懒连接：首次调用才建立 HTTP 连接（MultiServerMCPClient）
- 同步包装：MCP 是 async 的，用 asyncio.run 包装供同步节点调用
- 失败降级：MCP 不可用时抛异常，由调用方决定是否回退
"""
import asyncio
import json

MCP_METADATA_URL = "http://127.0.0.1:9100/mcp"
MCP_SQL_URL = "http://127.0.0.1:9101/mcp"

_client = None
_tools = None


def _get_tools():
    """懒加载并返回 {工具名: 工具对象}"""
    global _client, _tools
    if _tools is None:
        from langchain_mcp_adapters.client import MultiServerMCPClient
        _client = MultiServerMCPClient(
            {
                "metadata": {"url": MCP_METADATA_URL, "transport": "streamable_http"},
                "sql": {"url": MCP_SQL_URL, "transport": "streamable_http"},
            },
            tool_name_prefix=True,
        )
        _tools = {t.name: t for t in asyncio.run(_client.get_tools())}
    return _tools


def mcp_search_tables(query: str, top_k: int = 3) -> list[str]:
    """走 MCP metadata_server.search_tables"""
    tools = _get_tools()
    res = asyncio.run(tools["metadata_search_tables"].ainvoke({"query": query, "top_k": top_k}))
    text = res[0]["text"]
    return json.loads(text)["tables"]


def mcp_get_schema(query: str, top_k: int = 3) -> dict:
    """走 MCP metadata_server.get_schema"""
    tools = _get_tools()
    res = asyncio.run(tools["metadata_get_schema"].ainvoke({"query": query, "top_k": top_k}))
    return json.loads(res[0]["text"])


def mcp_get_join_keys(query: str, top_k: int = 3) -> dict:
    """走 MCP metadata_server.get_join_keys"""
    tools = _get_tools()
    res = asyncio.run(tools["metadata_get_join_keys"].ainvoke({"query": query, "top_k": top_k}))
    return json.loads(res[0]["text"])


def mcp_validate_sql(sql: str) -> tuple[bool, str]:
    """走 MCP sql_server.sql_check"""
    tools = _get_tools()
    res = asyncio.run(tools["sql_sql_check"].ainvoke({"sql": sql}))
    data = json.loads(res[0]["text"])
    return data["valid"], data["reason"]


def mcp_execute_select(sql: str, limit: int = 50) -> tuple[bool, list, str]:
    """走 MCP sql_server.sql_query

    Returns:
        (success, data, error)
    """
    tools = _get_tools()
    res = asyncio.run(tools["sql_sql_query"].ainvoke({"sql": sql, "limit": limit}))
    data = json.loads(res[0]["text"])
    return data["success"], data["data"], data["error"]
