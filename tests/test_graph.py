"""LangGraph 图构建单元测试"""
import pytest
from agent.graph import build_graph, should_handle_empty
from agent.state import AgentState


class TestGraphBuild:
    """测试 LangGraph 图构建"""

    def test_build_graph_returns_compiled_graph(self):
        graph = build_graph()
        assert graph is not None
        # 编译后的 graph 应该有 invoke 方法
        assert hasattr(graph, 'invoke')

    def test_graph_nodes_exist(self):
        graph = build_graph()
        nodes = graph.get_graph().nodes
        expected_nodes = {
            'understand_intent', 'select_tables', 'generate_sql',
            'execute_query', 'analyze_data', 'generate_report', 'handle_empty',
        }
        assert expected_nodes.issubset(set(nodes.keys()))


class TestConditionalEdge:
    """测试条件边逻辑"""

    def test_empty_data_goes_to_handle_empty(self):
        state: AgentState = {
            "query": "test",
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
        result = should_handle_empty(state)
        assert result == "handle_empty"

    def test_with_error_goes_to_handle_empty(self):
        state: AgentState = {
            "query": "test",
            "intent": None,
            "selected_tables": [],
            "table_schemas": {},
            "join_keys": {},
            "sql": None,
            "data": [],
            "analysis": None,
            "report": None,
            "error": "SQL执行错误",
        }
        result = should_handle_empty(state)
        assert result == "handle_empty"

    def test_with_data_goes_to_analyze(self):
        state: AgentState = {
            "query": "test",
            "intent": None,
            "selected_tables": [],
            "table_schemas": {},
            "join_keys": {},
            "sql": None,
            "data": [{"user_id": "U001", "amount": 100}],
            "analysis": None,
            "report": None,
            "error": None,
        }
        result = should_handle_empty(state)
        assert result == "analyze_data"
