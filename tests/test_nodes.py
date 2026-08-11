"""Agent 节点函数单元测试（mock 外部依赖）"""
import pytest
from unittest.mock import Mock, patch, MagicMock
from agent.state import AgentState


class TestHandleEmptyNode:
    """测试空数据处理节点"""

    def test_handle_empty_returns_prompt(self):
        from agent.nodes import handle_empty_node
        state: AgentState = {
            "query": "test query",
            "intent": "query",
            "selected_tables": ["users"],
            "table_schemas": {"users": "user_id, name"},
            "join_keys": {},
            "sql": "SELECT * FROM users",
            "data": [],
            "analysis": None,
            "report": None,
            "error": "查询无结果",
        }
        result = handle_empty_node(state)
        assert "report" in result
        assert "未查到" in result["report"]


class TestExecuteQueryNode:
    """测试 SQL 执行节点"""

    @patch("agent.nodes.get_pool")
    def test_sql_validation_rejected(self, mock_pool):
        """SQL 安全校验不通过时，应提前返回错误"""
        from agent.nodes import execute_query_node
        state: AgentState = {
            "query": "test",
            "intent": None,
            "selected_tables": [],
            "table_schemas": {},
            "join_keys": {},
            "sql": "DROP TABLE users",
            "data": [],
            "analysis": None,
            "report": None,
            "error": None,
        }
        result = execute_query_node(state)
        assert "error" in result
        assert "DROP" in result["error"]
        # 确保没有尝试获取数据库连接
        mock_pool.assert_not_called()


class TestUnderstandIntentNode:
    """测试意图理解节点"""

    @patch("agent.nodes.get_llm")
    def test_intent_query(self, mock_get_llm):
        """LLM 返回 'query' 时应识别为 query"""
        from agent.nodes import understand_intent
        mock_llm = MagicMock()
        mock_llm.invoke.return_value = Mock(content="query")
        mock_get_llm.return_value = mock_llm

        state: AgentState = {
            "query": "上月有多少笔交易",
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
        result = understand_intent(state)
        assert result["intent"] == "query"

    @patch("agent.nodes.get_llm")
    def test_intent_analysis(self, mock_get_llm):
        """LLM 返回 'analysis' 时应识别为 analysis"""
        from agent.nodes import understand_intent
        mock_llm = MagicMock()
        mock_llm.invoke.return_value = Mock(content="analysis")
        mock_get_llm.return_value = mock_llm

        state: AgentState = {
            "query": "欺诈趋势分析",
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
        result = understand_intent(state)
        assert result["intent"] == "analysis"

    @patch("agent.nodes.get_llm")
    def test_intent_fallback_to_query(self, mock_get_llm):
        """LLM 返回未知值时应 fallback 为 query"""
        from agent.nodes import understand_intent
        mock_llm = MagicMock()
        mock_llm.invoke.return_value = Mock(content="unknown_stuff")
        mock_get_llm.return_value = mock_llm

        state: AgentState = {
            "query": "随便问问",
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
        result = understand_intent(state)
        assert result["intent"] == "query"  # fallback
