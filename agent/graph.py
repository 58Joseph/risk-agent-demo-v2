"""
LangGraph 状态图构建
8节点工作流（含指代消解）+ 2个条件边
多轮对话：run_agent 支持 session_id + 会话记忆
"""
import os
import uuid
from langgraph.graph import StateGraph, END
from agent.state import AgentState
from agent.nodes import (
    resolve_query_node, understand_intent, select_tables_node, generate_sql_node,
    execute_query_node, analyze_data_node, generate_report_node,
    handle_empty_node,
)
from agent.config import settings
from agent.memory import get_memory


def should_handle_empty(state: AgentState) -> str:
    """条件边: 判断数据是否为空"""
    if not state.get("data") or state.get("error"):
        return "handle_empty"
    return "analyze_data"


def build_graph():
    """构建LangGraph状态图"""
    workflow = StateGraph(AgentState)

    # 添加8个节点
    workflow.add_node("resolve_query", resolve_query_node)
    workflow.add_node("understand_intent", understand_intent)
    workflow.add_node("select_tables", select_tables_node)
    workflow.add_node("generate_sql", generate_sql_node)
    workflow.add_node("execute_query", execute_query_node)
    workflow.add_node("analyze_data", analyze_data_node)
    workflow.add_node("generate_report", generate_report_node)
    workflow.add_node("handle_empty", handle_empty_node)

    # 设置入口
    workflow.set_entry_point("resolve_query")

    # 线性边
    workflow.add_edge("resolve_query", "understand_intent")
    workflow.add_edge("understand_intent", "select_tables")
    workflow.add_edge("select_tables", "generate_sql")
    workflow.add_edge("generate_sql", "execute_query")

    # 条件边: 数据是否为空
    workflow.add_conditional_edges(
        "execute_query",
        should_handle_empty,
        {
            "analyze_data": "analyze_data",
            "handle_empty": "handle_empty",
        },
    )

    # 汇聚到END
    workflow.add_edge("analyze_data", "generate_report")
    workflow.add_edge("generate_report", END)
    workflow.add_edge("handle_empty", END)

    return workflow.compile()


# 全局图实例
app_graph = build_graph()


def run_agent(query: str, session_id: str | None = None, use_memory: bool = True) -> dict:
    """运行Agent（支持多轮对话）

    Args:
        query: 用户本次问题
        session_id: 会话ID（同一会话共享记忆）；不传则每次都是新会话
        use_memory: 是否启用会话记忆（测试/单次调用可关闭）

    Returns:
        完整状态字典，含 session_id / chat_history / resolved_query 等
    """
    memory = get_memory() if use_memory else None
    sid = session_id or f"session-{uuid.uuid4().hex[:12]}"
    history = memory.get_history(sid) if memory else []

    initial_state: AgentState = {
        "query": query,
        "session_id": sid,
        "chat_history": history,
        "resolved_query": query,
        "intent": None,
        "selected_tables": [],
        "table_schemas": {},
        "join_keys": {},
        "sql": None,
        "data": [],
        "analysis": None,
        "report": None,
        "error": None,
    }
    # recursion_limit 防止Agent死循环
    result = app_graph.invoke(
        initial_state,
        config={"recursion_limit": settings.max_iterations},
    )

    # 回写会话记忆：把本轮（问题 -> 报告摘要）存入历史
    if memory and result.get("report"):
        memory.add_turn(sid, query, result["report"])
        result["chat_history"] = memory.get_history(sid)

    result["session_id"] = sid
    return result


if __name__ == "__main__":
    print("=" * 60)
    print("🛡️ 风控数据分析 Agent 测试（多轮对话）")
    print("=" * 60)

    sid = "test-session-demo"
    test_questions = [
        "上月欺诈交易有多少笔",
        "那风险事件呢？",
        "再查一下上月风险事件最多的是哪个地区",
    ]

    for q in test_questions:
        print(f"\n{'='*60}")
        print(f"问题: {q}")
        print("="*60)
        result = run_agent(q, session_id=sid)
        print(f"\n消解后问题: {result.get('resolved_query', 'N/A')}")
        print(f"SQL: {result.get('sql', 'N/A')}")
        print(f"数据量: {len(result.get('data', []))} 条")
        print(f"\n报告:\n{result.get('report', 'N/A')}")
