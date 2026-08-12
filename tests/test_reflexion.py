"""Reflexion (SQL 失败自愈) 测试

覆盖:
- should_retry_sql 条件边判定（成功/失败重试/达上限放弃）
- repair_sql_node 用错误信息重写 SQL（mock LLM）
- 图包含 repair_sql 节点与循环边
"""
import pytest
from unittest.mock import Mock, patch, MagicMock
from agent.state import AgentState
from agent.graph import build_graph, should_retry_sql, MAX_SQL_REPAIR_ATTEMPTS


class TestShouldRetrySql:
    """条件边判定逻辑"""

    def test_success_goes_analyze(self):
        state = {"data": [{"cnt": 5}], "error": None, "sql_attempts": 0}
        assert should_retry_sql(state) == "analyze_data"

    def test_failure_within_limit_goes_repair(self):
        state = {"data": [], "error": "SQL执行错误: xxx", "sql_attempts": 0}
        assert should_retry_sql(state) == "repair_sql"
        state = {"data": [], "error": "x", "sql_attempts": MAX_SQL_REPAIR_ATTEMPTS - 1}
        assert should_retry_sql(state) == "repair_sql"

    def test_failure_at_limit_goes_handle_empty(self):
        state = {"data": [], "error": "x", "sql_attempts": MAX_SQL_REPAIR_ATTEMPTS}
        assert should_retry_sql(state) == "handle_empty"

    def test_empty_data_no_error_goes_handle_empty(self):
        """合法查询但结果为空（无 error）→ handle_empty，不重试（防死循环）"""
        state = {"data": [], "error": None, "sql_attempts": 0}
        assert should_retry_sql(state) == "handle_empty"


class TestRepairSqlNode:
    """Reflexion 重写节点"""

    def _make_state(self, **overrides):
        state = {
            "query": "上月欺诈交易有多少笔",
            "session_id": "s1",
            "chat_history": [],
            "resolved_query": "上月欺诈交易有多少笔",
            "intent": "query",
            "selected_tables": ["transactions"],
            "table_schemas": {
                "transactions": "txn_id(交易ID), user_id(用户ID), amount(金额), is_fraud(是否欺诈)"
            },
            "join_keys": {},
            "sql": "SELECT COUNT(*) AS cnt, risk_rating FROM transactions WHERE is_fraud=1",
            "sql_attempts": 1,
            "last_sql_error": "Unknown column 'risk_rating' in 'field list'",
            "data": [],
            "analysis": None,
            "report": None,
            "error": "SQL执行错误: Unknown column risk_rating",
        }
        state.update(overrides)
        return state

    @patch("agent.nodes.get_llm")
    def test_repair_rewrites_sql_with_error(self, mock_get_llm):
        """应把错误信息传给 LLM 并递增 attempts"""
        from agent.nodes import repair_sql_node
        mock_llm = MagicMock()
        mock_llm.invoke.return_value = Mock(
            content="SELECT COUNT(*) AS cnt FROM transactions WHERE is_fraud=1"
        )
        mock_get_llm.return_value = mock_llm

        state = self._make_state()
        result = repair_sql_node(state)

        assert result["sql_attempts"] == 2
        assert "risk_rating" not in result["sql"]  # 重写后无错误列
        # 验证 prompt 确实包含错误信息（Reflexion 的关键）
        prompt = mock_llm.invoke.call_args[0][0]
        assert "Unknown column" in prompt
        assert "risk_rating" in prompt

    @patch("agent.nodes.safe_llm_call")
    def test_repair_llm_failure_keeps_prev_sql(self, mock_safe_llm_call):
        """LLM 重写失败时保留上次 SQL 并递增 attempts（不崩溃）"""
        from agent.nodes import repair_sql_node
        mock_safe_llm_call.side_effect = RuntimeError("LLM不可用")
        state = self._make_state()
        result = repair_sql_node(state)
        assert result["sql_attempts"] == 2
        assert result["sql"] == state["sql"]  # 保留原 SQL
        assert "重写失败" in (result["error"] or "")


class TestGraphWithReflexion:
    """图包含 Reflexion 循环"""

    def test_graph_has_repair_node(self):
        graph = build_graph()
        nodes = graph.get_graph().nodes
        assert "repair_sql" in nodes

    def test_repair_back_to_execute(self):
        """repair_sql 后应回到 execute_query（循环边）"""
        graph = build_graph()
        edges = graph.get_graph().edges
        # 检查是否存在 repair_sql -> execute_query 的边
        repair_edges = [e for e in edges if e.source == "repair_sql"]
        assert any(e.target == "execute_query" for e in repair_edges)
