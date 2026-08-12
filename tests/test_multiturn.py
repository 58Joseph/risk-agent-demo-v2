"""指代消解节点 + 多轮对话图测试（mock LLM）"""
import pytest
from unittest.mock import Mock, patch, MagicMock
from agent.state import AgentState


class TestResolveQueryNode:
    """测试指代消解节点"""

    def _make_state(self, query, history=None):
        return {
            "query": query,
            "session_id": "s1",
            "chat_history": history or [],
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

    def test_no_history_returns_query_unchanged(self):
        """无历史时直接返回原问题（不调用LLM）"""
        from agent.nodes import resolve_query_node
        state = self._make_state("上月欺诈交易有多少笔")
        result = resolve_query_node(state)
        assert result["resolved_query"] == "上月欺诈交易有多少笔"

    @patch("agent.nodes.get_llm")
    def test_with_history_resolves_reference(self, mock_get_llm):
        """有历史且 LLM 返回消解结果时，使用消解后的问题"""
        from agent.nodes import resolve_query_node
        mock_llm = MagicMock()
        mock_llm.invoke.return_value = Mock(content="上月风险事件有多少笔")
        mock_get_llm.return_value = mock_llm

        history = [
            {"role": "user", "content": "上月欺诈交易有多少笔"},
            {"role": "assistant", "content": "上月共有 26 笔欺诈交易"},
        ]
        state = self._make_state("那风险事件呢？", history)
        result = resolve_query_node(state)
        assert result["resolved_query"] == "上月风险事件有多少笔"

    @patch("agent.nodes.get_llm")
    def test_llm_failure_falls_back_to_query(self, mock_get_llm):
        """LLM 异常时回退到原始问题，不影响主流程"""
        from agent.nodes import resolve_query_node
        mock_get_llm.side_effect = RuntimeError("LLM不可用")
        history = [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"}]
        state = self._make_state("那风险事件呢？", history)
        result = resolve_query_node(state)
        assert result["resolved_query"] == "那风险事件呢？"

    @patch("agent.nodes.get_llm")
    def test_llm_empty_response_falls_back(self, mock_get_llm):
        """LLM 返回空串时回退到原始问题"""
        from agent.nodes import resolve_query_node
        mock_llm = MagicMock()
        mock_llm.invoke.return_value = Mock(content="   ")
        mock_get_llm.return_value = mock_llm
        history = [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"}]
        state = self._make_state("那风险事件呢？", history)
        result = resolve_query_node(state)
        assert result["resolved_query"] == "那风险事件呢？"


class TestGraphMultiTurn:
    """测试图结构与多轮入口"""

    def test_graph_has_resolve_node(self):
        """图应包含 resolve_query 节点"""
        from agent.graph import build_graph
        graph = build_graph()
        nodes = graph.get_graph().nodes
        assert "resolve_query" in nodes
        assert "understand_intent" in nodes

    @patch("agent.graph.app_graph")
    def test_run_agent_supports_session(self, mock_graph):
        """run_agent 应返回 session_id 且支持多轮"""
        from agent.graph import run_agent
        mock_graph.invoke.return_value = {
            "query": "测试问题A",
            "session_id": "e2e-session",
            "resolved_query": "测试问题A",
            "report": "测试报告A",
            "sql": "SELECT 1",
            "data": [],
            "error": None,
        }
        # 多轮记忆测试关注 checkpointer，语义缓存会误命中短句 mock 问题 → 关闭
        r1 = run_agent("测试问题A", session_id="e2e-session", use_cache=False)
        assert r1.get("session_id") == "e2e-session"
        assert r1.get("resolved_query") == "测试问题A"
        # 第二轮同一会话应带上历史
        r2 = run_agent("测试问题B", session_id="e2e-session", use_cache=False)
        assert r2.get("session_id") == "e2e-session"
        assert r2.get("chat_history")  # 有历史

    @patch("agent.graph.app_graph")
    def test_run_agent_generates_session(self, mock_graph):
        """不传 session_id 时应自动生成"""
        from agent.graph import run_agent
        mock_graph.invoke.return_value = {
            "query": "测试问题",
            "session_id": "x",
            "resolved_query": "测试问题",
            "report": "测试报告",
            "sql": "SELECT 1",
            "data": [],
            "error": None,
        }
        r = run_agent("测试问题", use_memory=False)
        assert r.get("session_id", "").startswith("session-")
