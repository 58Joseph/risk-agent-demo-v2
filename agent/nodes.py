"""
Agent 7个节点函数
意图理解 → 表选择 → SQL生成 → 执行查询 → 数据分析 → 报告生成 → 空数据处理
工程化增强: pydantic-settings配置 + tenacity重试 + logging日志 + Langfuse可观测
"""
import os
import re
import time
import threading
import pymysql
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
from langchain_deepseek import ChatDeepSeek

from agent.state import AgentState
from agent.config import settings
from agent.observability import (
    logger, log_node_start, log_node_end, log_error, trace_llm_call,
)
from agent.prompts import (
    RESOLVE_QUERY_PROMPT, INTENT_PROMPT, SQL_GEN_PROMPT, SQL_REPAIR_PROMPT,
    ANALYSIS_PROMPT, REPORT_PROMPT, EMPTY_DATA_PROMPT,
)
from agent.table_index import select_tables
from agent.db_pool import get_pool


def format_history_for_prompt(history) -> str:
    """把会话历史格式化为可注入 Prompt 的文本

    例：
    [用户] 上月欺诈交易有多少笔
    [助手] 上月共有 26 笔欺诈交易...
    """
    lines = []
    for turn in history:
        role_label = "用户" if turn.get("role") == "user" else "助手"
        content = str(turn.get("content", "")).strip()
        # 摘要截断，避免历史过长挤占上下文
        if len(content) > 300:
            content = content[:300] + "..."
        lines.append(f"[{role_label}] {content}")
    return "\n".join(lines)

# 设置HuggingFace镜像
os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type((TimeoutError, ConnectionError, Exception)),
    before_sleep=lambda rs: logger.warning(f"LLM调用失败，第{rs.attempt_number}次重试...")
)
def safe_llm_call(llm, prompt, node_name="llm"):
    """带重试的LLM调用 - tenacity容错 + Phase 8 trace 上报（token/耗时/成本）"""
    t0 = time.time()
    response = llm.invoke(prompt)
    trace_llm_call(node_name, prompt, response, (time.time() - t0) * 1000)
    return response


# ---- LLM 单例（避免每个节点重复创建实例） ----
# 使用 threading.local：FastAPI 多线程环境下每个线程持有独立 LLM 实例，
# 避免 httpx.Client 跨线程复用导致的连接异常
_llm_local = threading.local()


def get_llm():
    """获取DeepSeek LLM实例（线程本地单例，从settings读取配置）"""
    llm = getattr(_llm_local, "instance", None)
    if llm is None:
        llm = ChatDeepSeek(
            model=settings.deepseek_model,
            api_key=settings.deepseek_api_key,
            temperature=settings.llm_temperature,
        )
        _llm_local.instance = llm
    return llm


def _effective_query(state: AgentState) -> str:
    """获取下游节点统一使用的完整问题（优先用指代消解后的）"""
    return state.get("resolved_query") or state["query"]


def resolve_query_node(state: AgentState) -> AgentState:
    """节点0: 指代消解（多轮对话核心）

    结合最近会话历史，把用户最新问题改写成完整自包含问题。
    例: 历史「上月欺诈交易有多少笔」+ 当前「那风险事件呢？」
        → 「上月风险事件有多少笔」
    无历史或问题已自包含时，原样返回。
    """
    log_node_start("resolve_query", state)
    start = time.time()
    query = state["query"]
    history = state.get("chat_history") or []

    if not history:
        result = {"resolved_query": query}
        log_node_end("resolve_query", result, (time.time() - start) * 1000)
        return result

    history_str = format_history_for_prompt(history)
    prompt = RESOLVE_QUERY_PROMPT.format(query=query, history=history_str)
    try:
        llm = get_llm()
        response = safe_llm_call(llm, prompt, node_name="resolve_query")
        resolved = response.content.strip().strip('"').strip("'")
        if not resolved:
            resolved = query
        logger.info(f"[resolve_query] 原始: {query!r} -> 消解后: {resolved!r}")
    except Exception as e:
        log_error("resolve_query", e)
        resolved = query  # 消解失败则回退到原始问题

    result = {"resolved_query": resolved}
    log_node_end("resolve_query", result, (time.time() - start) * 1000)
    return result


def understand_intent(state: AgentState) -> AgentState:
    """节点1: 意图理解"""
    log_node_start("understand_intent", state)
    start = time.time()
    llm = get_llm()
    query = _effective_query(state)
    prompt = INTENT_PROMPT.format(query=query)
    response = safe_llm_call(llm, prompt, node_name="understand_intent")
    intent = response.content.strip().lower()
    if "query" in intent:
        intent = "query"
    elif "analysis" in intent:
        intent = "analysis"
    elif "report" in intent:
        intent = "report"
    else:
        intent = "query"
    result = {"intent": intent}
    log_node_end("understand_intent", result, (time.time() - start) * 1000)
    return result


def select_tables_node(state: AgentState) -> AgentState:
    """节点2: 表选择（规则+RAG+表关系扩展）
    V2 Phase 6: 支持 MCP 模式（agent 走 MCP 工具，不直接 import 内部函数）
    """
    log_node_start("select_tables", state)
    start = time.time()
    query = _effective_query(state)
    if getattr(settings, "use_mcp_tools", False):
        from agent.mcp_client import mcp_search_tables, mcp_get_schema, mcp_get_join_keys
        tables = mcp_search_tables(query, top_k=3)
        schemas = mcp_get_schema(query, top_k=3)
        join_keys = mcp_get_join_keys(query, top_k=3)
        # 保证 schemas/join_keys 至少包含选中的表
        for t in tables:
            schemas.setdefault(t, "")
            join_keys.setdefault(t, "")
        result = {"selected_tables": tables, "table_schemas": schemas, "join_keys": join_keys}
    else:
        tables, schemas, join_keys = select_tables(query)
        result = {"selected_tables": tables, "table_schemas": schemas, "join_keys": join_keys}
    log_node_end("select_tables", result, (time.time() - start) * 1000)
    return result


def generate_sql_node(state: AgentState) -> AgentState:
    """节点3: SQL生成（注入schema + join_keys，支持多表JOIN）"""
    log_node_start("generate_sql", state)
    start = time.time()
    schemas = state["table_schemas"]
    schema_str = "\n".join([f"表 {t}: {s}" for t, s in schemas.items()])
    # 构建表关联关系提示
    join_keys = state.get("join_keys", {})
    join_str = "\n".join([f"  {t}: {k}" for t, k in join_keys.items()]) if join_keys else "无"
    llm = get_llm()
    query = _effective_query(state)
    prompt = SQL_GEN_PROMPT.format(query=query, schemas=schema_str, join_keys=join_str)
    response = safe_llm_call(llm, prompt, node_name="generate_sql")
    sql = response.content.strip()
    sql = re.sub(r"^```sql\s*", "", sql)
    sql = re.sub(r"^```\s*", "", sql)
    sql = re.sub(r"\s*```$", "", sql)
    result = {"sql": sql}
    log_node_end("generate_sql", result, (time.time() - start) * 1000)
    return result


# 兼容别名：SQL 校验逻辑已抽到 sql_safety.py（MCP server 可轻量复用）
from agent.sql_safety import validate_sql as _validate_sql


def execute_query_node(state: AgentState) -> AgentState:
    """节点4: 执行查询（MySQL）- 含安全校验和错误兜底
    Reflexion: 失败时把错误写入 last_sql_error，供 repair_sql_node 重写重试
    V2 Phase 6: 支持 MCP 模式（agent 走 MCP 工具执行 SQL）
    """
    log_node_start("execute_query", state)
    start = time.time()
    sql = state["sql"]

    if getattr(settings, "use_mcp_tools", False):
        from agent.mcp_client import mcp_execute_select
        success, data, error = mcp_execute_select(sql, limit=50)
        if success:
            logger.info(f"[execute_query/MCP] 查询成功，{len(data)}条数据")
            result = {"data": data, "last_sql_error": None}
        else:
            logger.warning(f"[execute_query/MCP] 失败: {error}")
            result = {"data": [], "error": error, "last_sql_error": error}
        log_node_end("execute_query", result, (time.time() - start) * 1000)
        return result

    # 安全校验
    valid, reason = _validate_sql(sql)
    if not valid:
        logger.warning(f"[execute_query] SQL安全校验拒绝: {reason}")
        result = {"data": [], "error": f"SQL安全校验失败: {reason}", "last_sql_error": reason}
        log_node_end("execute_query", result, (time.time() - start) * 1000)
        return result

    try:
        conn = get_pool().get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(sql)
            rows = cursor.fetchall()
            # Decimal/datetime转可序列化类型
            data = []
            for row in rows:
                clean_row = {}
                for k, v in row.items():
                    if hasattr(v, "__float__") and not isinstance(v, bool):
                        clean_row[k] = float(v)
                    elif hasattr(v, "isoformat"):
                        clean_row[k] = v.isoformat()
                    else:
                        clean_row[k] = v
                data.append(clean_row)
            logger.info(f"[execute_query] 查询成功，{len(data)}条数据")
            result = {"data": data, "last_sql_error": None}
        finally:
            get_pool().return_connection(conn)
    except pymysql.Error as e:
        log_error("execute_query", e)
        result = {"data": [], "error": f"SQL执行错误: {e}", "last_sql_error": str(e)}
    except Exception as e:
        log_error("execute_query", e)
        result = {"data": [], "error": f"系统错误: {e}", "last_sql_error": str(e)}
    log_node_end("execute_query", result, (time.time() - start) * 1000)
    return result


def repair_sql_node(state: AgentState) -> AgentState:
    """节点3b (Reflexion): 根据执行错误重写 SQL

    把上次失败 SQL + 错误信息注入 SQL_REPAIR_PROMPT，让 LLM 带着"教训"重写。
    sql_attempts +1（图条件边用它在达到上限后停止重试）。
    """
    log_node_start("repair_sql", state)
    start = time.time()
    schemas = state["table_schemas"]
    schema_str = "\n".join([f"表 {t}: {s}" for t, s in schemas.items()])
    join_keys = state.get("join_keys", {})
    join_str = "\n".join([f"  {t}: {k}" for t, k in join_keys.items()]) if join_keys else "无"
    query = _effective_query(state)
    prev_sql = state.get("sql") or ""
    sql_error = state.get("last_sql_error") or (state.get("error") or "")

    prompt = SQL_REPAIR_PROMPT.format(
        query=query,
        prev_sql=prev_sql,
        sql_error=sql_error,
        schemas=schema_str,
        join_keys=join_str,
    )
    try:
        llm = get_llm()  # 放 try 内：get_llm 失败也要兜底
        response = safe_llm_call(llm, prompt, node_name="repair_sql")
        sql = response.content.strip()
        sql = re.sub(r"^```sql\s*", "", sql)
        sql = re.sub(r"^```\s*", "", sql)
        sql = re.sub(r"\s*```$", "", sql)
        attempts = (state.get("sql_attempts") or 0) + 1
        logger.info(f"[repair_sql] 第{attempts}次重写成功")
        result = {"sql": sql, "sql_attempts": attempts, "error": None, "last_sql_error": None}
    except Exception as e:
        log_error("repair_sql", e)
        attempts = (state.get("sql_attempts") or 0) + 1
        result = {"sql": prev_sql, "sql_attempts": attempts, "error": f"SQL重写失败: {e}"}
    log_node_end("repair_sql", result, (time.time() - start) * 1000)
    return result


def analyze_data_node(state: AgentState) -> AgentState:
    """节点5: 数据分析"""
    log_node_start("analyze_data", state)
    start = time.time()
    data = state["data"]
    if not data:
        return {"analysis": ""}
    data_str = str(data[:10])
    llm = get_llm()
    query = _effective_query(state)
    prompt = ANALYSIS_PROMPT.format(query=query, data=data_str)
    response = safe_llm_call(llm, prompt, node_name="analyze_data")
    result = {"analysis": response.content}
    log_node_end("analyze_data", result, (time.time() - start) * 1000)
    return result


def generate_report_node(state: AgentState) -> AgentState:
    """节点6: 报告生成"""
    log_node_start("generate_report", state)
    start = time.time()
    data_str = str(state["data"][:10])
    llm = get_llm()
    query = _effective_query(state)
    prompt = REPORT_PROMPT.format(
        query=query,
        analysis=state.get("analysis", ""),
        data=data_str,
    )
    response = safe_llm_call(llm, prompt, node_name="generate_report")
    result = {"report": response.content}
    log_node_end("generate_report", result, (time.time() - start) * 1000)
    return result


def handle_empty_node(state: AgentState) -> AgentState:
    """节点7: 空数据处理"""
    log_node_start("handle_empty", state)
    logger.info("[handle_empty] 数据为空，返回提示")
    return {"report": EMPTY_DATA_PROMPT}


def extract_preferences_node(state: AgentState) -> AgentState:
    """节点8 (Phase 7): 抽取用户长期偏好写入跨会话记忆 Store

    每轮对话后调用：从"用户问题 + 报告"抽取偏好（业务域/过滤条件/指标/风格），
    写入 SqliteStore。供后续新 session 召回，实现跨会话主动服务。
    """
    log_node_start("extract_preferences", state)
    start = time.time()
    # 用跨会话 user_id（run_agent 传入），而非 session_id——保证跨会话可召回
    user_id = state.get("user_id") or state.get("session_id") or "anonymous"

    try:
        from agent.memory_store import save_user_preferences
        from agent.prompts import EXTRACT_PREFERENCES_PROMPT

        conversation = (
            f"用户: {state.get('query', '')}\n"
            f"助手: {(state.get('report') or '')[:500]}"
        )
        llm = get_llm()
        prompt = EXTRACT_PREFERENCES_PROMPT.format(conversation=conversation)
        response = safe_llm_call(llm, prompt, node_name="extract_preferences")
        text = response.content.strip()
        # 解析 JSON 数组（容忍 markdown 代码块包裹）
        import json as _json
        text = text.replace("```json", "").replace("```", "").strip()
        prefs = _json.loads(text) if text else []
        if isinstance(prefs, list) and prefs:
            save_user_preferences(user_id, prefs)
            logger.info(f"[extract_preferences] 抽取并保存 {len(prefs)} 条偏好")
            result = {"preferences_extracted": len(prefs)}
        else:
            result = {"preferences_extracted": 0}
    except Exception as e:
        log_error("extract_preferences", e)
        result = {"preferences_extracted": 0}
    log_node_end("extract_preferences", result, (time.time() - start) * 1000)
    return result
