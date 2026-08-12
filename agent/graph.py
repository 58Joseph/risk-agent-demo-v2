"""
LangGraph 状态图构建
8节点工作流（含指代消解）+ 2个条件边
多轮对话：checkpointer（SQLite持久化）按 thread_id 管理会话记忆

V2 变化（Phase 2）:
- 用 LangGraph 原生 checkpointer（SqliteSaver）替换自写 memory.py
  - thread_id = session_id：同一会话共享记忆
  - SQLite 持久化：服务重启后会话历史不丢（durable execution）
  - 支持 time-travel 调试 / 断点恢复
"""
import os
import uuid
from langgraph.graph import StateGraph, END
from langgraph.checkpoint.sqlite import SqliteSaver
from agent.state import AgentState
from agent.nodes import (
    resolve_query_node, understand_intent, select_tables_node, generate_sql_node,
    execute_query_node, analyze_data_node, generate_report_node,
    handle_empty_node, repair_sql_node, extract_preferences_node,
)
from agent.config import settings
from agent.observability import logger, start_trace, end_trace, get_run_stats
from agent.semantic_cache import query_semantic_cache, save_to_cache

# 会话历史裁剪：只保留最近 N 轮（每轮 = user + assistant 两条）
MAX_HISTORY_TURNS = 6

# Reflexion：SQL 失败最大重写次数（超过则放弃走 handle_empty）
MAX_SQL_REPAIR_ATTEMPTS = 3


def should_handle_empty(state: AgentState) -> str:
    """条件边: 判断数据是否为空"""
    if not state.get("data") or state.get("error"):
        return "handle_empty"
    return "analyze_data"


def should_retry_sql(state: AgentState) -> str:
    """条件边 (Reflexion): SQL 执行失败时是否重写重试
    - 执行报错（error 非空）且重试次数 < 上限 → repair_sql（带错误重写）
    - 执行报错且已达上限 → handle_empty（放弃，兜底）
    - 无错误：数据为空 → handle_empty；有数据 → analyze_data
    注意：空数据（合法查询结果为空）不重试——只有执行报错才值得重写
    """
    if state.get("error"):
        attempts = state.get("sql_attempts") or 0
        if attempts < MAX_SQL_REPAIR_ATTEMPTS:
            return "repair_sql"
        return "handle_empty"
    if not state.get("data"):
        return "handle_empty"
    return "analyze_data"


def build_graph(checkpointer=None):
    """构建LangGraph状态图

    Args:
        checkpointer: 可选持久化后端（SqliteSaver/InMemorySaver等）；
                      不传则无记忆（测试用）
    """
    workflow = StateGraph(AgentState)

    # 添加10个节点（含 Reflexion 的 repair_sql + Phase 7 的 extract_preferences）
    workflow.add_node("resolve_query", resolve_query_node)
    workflow.add_node("understand_intent", understand_intent)
    workflow.add_node("select_tables", select_tables_node)
    workflow.add_node("generate_sql", generate_sql_node)
    workflow.add_node("execute_query", execute_query_node)
    workflow.add_node("repair_sql", repair_sql_node)
    workflow.add_node("analyze_data", analyze_data_node)
    workflow.add_node("generate_report", generate_report_node)
    workflow.add_node("handle_empty", handle_empty_node)
    workflow.add_node("extract_preferences", extract_preferences_node)

    # 设置入口
    workflow.set_entry_point("resolve_query")

    # 线性边
    workflow.add_edge("resolve_query", "understand_intent")
    workflow.add_edge("understand_intent", "select_tables")
    workflow.add_edge("select_tables", "generate_sql")
    workflow.add_edge("generate_sql", "execute_query")

    # Reflexion 循环：execute_query 失败 → repair_sql 重写 → 回到 execute_query
    workflow.add_edge("repair_sql", "execute_query")
    workflow.add_conditional_edges(
        "execute_query",
        should_retry_sql,
        {
            "analyze_data": "analyze_data",
            "repair_sql": "repair_sql",
            "handle_empty": "handle_empty",
        },
    )

    # 汇聚到END（Phase 7: report 后做偏好抽取再收尾）
    workflow.add_edge("analyze_data", "generate_report")
    workflow.add_edge("generate_report", "extract_preferences")
    workflow.add_edge("handle_empty", "extract_preferences")
    workflow.add_edge("extract_preferences", END)

    return workflow.compile(checkpointer=checkpointer)


# 全局图实例：SQLite checkpointer 持久化会话记忆
# checkpoints.db 落盘在工作目录（gitignore 已忽略 *.db）
# 注: SqliteSaver.from_conn_string() 返回 context manager（with 块内使用）；
#     长期运行的服务需自持连接（check_same_thread=False 适配 FastAPI 多线程）
_checkpointer = None
if getattr(settings, "checkpoint_enabled", True):
    import sqlite3
    _cp_conn = sqlite3.connect(
        getattr(settings, "checkpoint_path", "checkpoints.db"),
        check_same_thread=False,
    )
    _checkpointer = SqliteSaver(_cp_conn)
app_graph = build_graph(checkpointer=_checkpointer)


def _get_history_from_checkpoint(config: dict) -> list:
    """从 checkpointer 读取该 thread 的会话历史（跨进程/重启可恢复）"""
    if app_graph.checkpointer is None:
        return []
    try:
        snap = app_graph.get_state(config)
        history = (snap.values or {}).get("chat_history") or []
        return list(history)
    except Exception:
        return []


def _write_history_to_checkpoint(config: dict, history: list):
    """把最新会话历史写回 checkpointer（供下一轮读取）"""
    if app_graph.checkpointer is None:
        return
    try:
        app_graph.update_state(config, {"chat_history": history})
    except Exception:
        pass


def _recall_memory_context(user_id: str) -> str:
    """从跨会话 Store 召回用户偏好，格式化为可注入的上下文文本"""
    try:
        from agent.memory_store import recall_user_preferences
        prefs = recall_user_preferences(user_id)
        if not prefs:
            return ""
        lines = ["[用户长期偏好（跨会话记忆）]"]
        for p in prefs[:5]:
            parts = []
            if p.get("domain"):
                parts.append(f"业务域={p['domain']}")
            if p.get("filter"):
                parts.append(f"常用条件={p['filter']}")
            if p.get("metric"):
                parts.append(f"关注指标={p['metric']}")
            if p.get("style"):
                parts.append(f"风格={p['style']}")
            if parts:
                lines.append(" - " + "，".join(parts))
        return "\n".join(lines)
    except Exception:
        return ""


# Phase 7: 记忆问答快速路径——匹配"询问历史偏好"的问题
_MEMORY_QUERY_KEYWORDS = ["上次", "之前", "以前", "关注", "偏好", "习惯", "常看", "常查", "我喜欢", "我关心"]


def _is_memory_query(query: str) -> bool:
    """判断是否属于"询问用户历史偏好"类问题（不走 SQL 管线）"""
    return any(kw in query for kw in _MEMORY_QUERY_KEYWORDS) and (
        "指标" in query or "关注" in query or "偏好" in query
        or "习惯" in query or "常" in query
    )


def _answer_from_memory(user_id: str) -> dict:
    """从跨会话 Store 生成记忆问答的回答"""
    from agent.memory_store import get_user_preferences
    prefs = get_user_preferences(user_id)
    if not prefs:
        return {
            "resolved_query": "我上次关注的指标",
            "report": "目前还没有你的历史偏好记录。多问几个风控问题后，我会记住你关注的业务域和指标。",
            "data": [], "sql": None, "error": None,
        }
    lines = ["根据你的历史查询，我记录到以下偏好：", ""]
    for i, p in enumerate(prefs, 1):
        parts = []
        if p.get("domain"):
            parts.append(f"业务域：{p['domain']}")
        if p.get("filter"):
            parts.append(f"常用条件：{p['filter']}")
        if p.get("metric"):
            parts.append(f"关注指标：{p['metric']}")
        if p.get("style"):
            parts.append(f"输出风格：{p['style']}")
        if parts:
            lines.append(f"{i}. " + "；".join(parts))
    lines.append("")
    lines.append("我可以按这些偏好直接帮你查询，例如：查一下欺诈交易的笔数。")
    return {
        "resolved_query": "我上次关注的指标",
        "report": "\n".join(lines),
        "data": [], "sql": None, "error": None,
    }


def run_agent(query: str, session_id: str | None = None, use_memory: bool = True,
              user_id: str | None = None, use_cache: bool = True) -> dict:
    """运行Agent（多轮对话，checkpointer 持久化记忆）

    Args:
        query: 用户本次问题
        session_id: 会话ID（thread_id，同一会话共享记忆）；不传则每次都是新会话
        use_memory: 是否启用会话记忆（测试/单次调用可关闭）
        user_id: 跨会话用户标识（Phase 7 长期记忆按此维度召回）；默认取 session_id
        use_cache: 是否启用语义缓存（Phase 8；Eval 跑分传 False 保证真实跑 LLM）

    Returns:
        完整状态字典，含 session_id / chat_history / resolved_query 等
    """
    start_trace("risk-agent-run", {"query": query, "use_memory": use_memory, "use_cache": use_cache})
    sid = session_id or f"session-{uuid.uuid4().hex[:12]}"
    uid = user_id or sid
    config = {
        "configurable": {"thread_id": sid},
        "recursion_limit": settings.max_iterations,
    }

    # Phase 7: 记忆问答快速路径——"我上次关注什么指标"这类问题不走 SQL 管线
    if use_memory and _is_memory_query(query):
        result = _answer_from_memory(uid)
        result["session_id"] = sid
        result["chat_history"] = []
        end_trace(result)
        return result

    # Phase 8: 语义缓存命中检查——相似问题直接返回历史结果（省 token + 提速）
    if use_cache and settings.enable_semantic_cache:
        hit, sim, saved_tokens = query_semantic_cache(query)
        if hit is not None:
            logger.info(f"[semantic_cache] 命中 (sim={sim}, 省约 {saved_tokens} tokens)，直接返回")
            hit = dict(hit)  # 拷贝，避免污染缓存条目
            hit["session_id"] = sid
            hit["_cache_hit"] = True
            hit["_cache_sim"] = sim
            hit["_saved_tokens"] = saved_tokens
            hit.setdefault("chat_history", [])
            end_trace({"cache_hit": True, "query": query})
            return hit

    # 从 checkpointer 恢复历史（支持重启后继续）
    history = _get_history_from_checkpoint(config) if use_memory else []

    # Phase 7: 注入跨会话用户偏好（新 session 也能感知"老用户"）
    if use_memory:
        mem_ctx = _recall_memory_context(uid)
        if mem_ctx:
            history = [{"role": "system", "content": mem_ctx}] + history

    initial_state: AgentState = {
        "query": query,
        "session_id": sid,
        "user_id": uid,
        "chat_history": history,
        "resolved_query": query,
        "intent": None,
        "selected_tables": [],
        "table_schemas": {},
        "join_keys": {},
        "sql": None,
        "sql_attempts": 0,
        "last_sql_error": None,
        "data": [],
        "analysis": None,
        "report": None,
        "error": None,
    }
    result = app_graph.invoke(initial_state, config=config)

    # 回写会话记忆：把本轮（问题 -> 报告摘要）追加到历史，写回 checkpointer
    if use_memory and result.get("report"):
        # 排除注入的 system 记忆上下文（只回写真正的对话轮次）
        base_history = [t for t in history if t.get("role") != "system"]
        new_history = list(base_history) + [
            {"role": "user", "content": query},
            {"role": "assistant", "content": result["report"]},
        ]
        # 裁剪：保留最近 MAX_HISTORY_TURNS 轮
        if len(new_history) > MAX_HISTORY_TURNS * 2:
            new_history = new_history[-(MAX_HISTORY_TURNS * 2):]
        _write_history_to_checkpoint(config, new_history)
        result["chat_history"] = new_history

    result["session_id"] = sid

    # Phase 8: LLM 统计（token/耗时/成本）+ 写语义缓存
    stats = get_run_stats()
    result["_trace_id"] = stats["trace_id"]
    result["_llm_calls"] = stats["llm_calls"]
    result["_token_used"] = stats["total_tokens"]
    result["_cost_estimate"] = stats["cost_estimate_rmb"]
    result["_llm_latency_ms"] = stats["llm_latency_ms"]
    if use_cache and settings.enable_semantic_cache and result.get("report"):
        save_to_cache(query, result, stats["total_tokens"])

    end_trace(result)
    return result


def stream_agent(query: str, session_id: str | None = None, use_memory: bool = True):
    """流式运行Agent（节点级流式输出）

    用 graph.stream(stream_mode="updates") 逐节点产出，每次 yield:
        {"node": 节点名, "status": "running"|"done", "detail": 摘要}
    供 FastAPI SSE 推送给前端展示"正在做什么"。

    与 run_agent 共用 checkpointer 历史读写，保证流式/非流式会话记忆一致。
    """
    sid = session_id or f"session-{uuid.uuid4().hex[:12]}"
    config = {
        "configurable": {"thread_id": sid},
        "recursion_limit": settings.max_iterations,
    }
    history = _get_history_from_checkpoint(config) if use_memory else []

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
        "sql_attempts": 0,
        "last_sql_error": None,
        "data": [],
        "analysis": None,
        "report": None,
        "error": None,
    }

    for chunk in app_graph.stream(initial_state, config=config, stream_mode="updates"):
        for node_name, update in chunk.items():
            # 节点开始（stream 的 updates 模式只给结束后的更新，这里统一标记 done 带摘要）
            detail = _node_summary(node_name, update)
            yield {"node": node_name, "status": "done", "detail": detail, "session_id": sid}

    # 取最终结果回写会话记忆
    final = app_graph.get_state(config)
    result = final.values if final else {}
    if use_memory and result.get("report"):
        new_history = list(history) + [
            {"role": "user", "content": query},
            {"role": "assistant", "content": result["report"]},
        ]
        if len(new_history) > MAX_HISTORY_TURNS * 2:
            new_history = new_history[-(MAX_HISTORY_TURNS * 2):]
        _write_history_to_checkpoint(config, new_history)
        result["chat_history"] = new_history
    result["session_id"] = sid
    yield {"node": "__final__", "status": "done", "detail": result, "session_id": sid}


# 节点名 -> 前端展示文案
NODE_LABELS = {
    "resolve_query": "指代消解",
    "understand_intent": "意图理解",
    "select_tables": "表选择（规则+RAG）",
    "generate_sql": "SQL 生成",
    "execute_query": "执行查询（安全校验）",
    "analyze_data": "数据分析",
    "generate_report": "报告生成",
    "handle_empty": "空数据处理",
}


def _node_summary(node_name: str, update: dict) -> str:
    """把节点更新转成一句话摘要（前端展示）"""
    label = NODE_LABELS.get(node_name, node_name)
    if node_name == "resolve_query":
        return f"完成指代消解 → {update.get('resolved_query', '')}"
    if node_name == "understand_intent":
        return f"识别意图: {update.get('intent', '')}"
    if node_name == "select_tables":
        return f"选中 {len(update.get('selected_tables', []))} 张表: {', '.join(update.get('selected_tables', []))}"
    if node_name == "generate_sql":
        sql = (update.get("sql") or "").replace("\n", " ")
        return f"SQL: {sql[:80]}"
    if node_name == "execute_query":
        n = len(update.get("data") or [])
        err = update.get("error")
        return f"查询 {n} 条数据" + (f"，错误: {err[:50]}" if err else "")
    if node_name == "analyze_data":
        return "数据分析完成"
    if node_name == "generate_report":
        return "报告生成完成"
    if node_name == "handle_empty":
        return "数据为空，已兜底"
    return f"{label}完成"


if __name__ == "__main__":
    print("=" * 60)
    print("🛡️ 风控数据分析 Agent 测试（多轮对话 · checkpointer 持久化）")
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
