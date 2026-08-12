"""Agent状态定义 - LangGraph TypedDict"""
from typing import TypedDict, List, Dict, Optional


class ChatTurn(TypedDict, total=False):
    """一轮对话记录（多轮对话记忆用）"""
    role: str                # user / assistant
    content: str             # 内容（问题原文或报告文本）


class AgentState(TypedDict):
    query: str                              # 用户原始问题
    session_id: Optional[str]               # 会话ID（多轮对话分组用）
    user_id: Optional[str]                  # 跨会话用户标识（Phase 7 长期记忆维度）
    chat_history: List[ChatTurn]            # 会话历史（最近N轮，供指代消解/上下文注入）
    resolved_query: str                     # 指代消解后的完整自包含问题（下游节点统一使用）
    intent: Optional[str]                   # 意图分类: query/analysis/report
    selected_tables: List[str]              # 选中的表名
    table_schemas: Dict[str, str]           # 选中表的schema
    join_keys: Dict[str, str]               # 选中表的关联关系（表名 -> join_keys描述）
    sql: Optional[str]                      # 生成的SQL
    sql_attempts: int                       # SQL 生成/重写次数（Reflexion 用，上限防死循环）
    last_sql_error: Optional[str]           # 上次 SQL 执行错误（Reflexion 注入重写 prompt）
    data: List[Dict]                        # 查询结果
    analysis: Optional[str]                 # 分析结果
    report: Optional[str]                   # 最终报告
    error: Optional[str]                    # 错误信息
    preferences_extracted: Optional[int]    # Phase 7: 本轮抽取的偏好数
