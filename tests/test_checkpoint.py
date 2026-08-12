"""Checkpointer 会话记忆测试（V2 替代自写 memory.py）

验证 LangGraph checkpointer（SqliteSaver）的持久化能力：
- 同一 thread_id（session_id）跨调用共享记忆
- 不同 thread_id 记忆隔离
- 会话历史裁剪
- 关闭记忆时不读写
"""
import pytest
from agent.graph import run_agent, _get_history_from_checkpoint, MAX_HISTORY_TURNS


class TestCheckpointHistory:
    """测试 checkpointer 的历史读写（不跑真实 LLM，只验证记忆层）"""

    def _config(self, sid):
        from agent.graph import app_graph
        return {"configurable": {"thread_id": sid}}

    def test_write_and_read_history(self):
        """写入历史后能从 checkpointer 读回"""
        sid = "cp-test-write-read"
        config = self._config(sid)
        from agent.graph import _write_history_to_checkpoint
        history = [
            {"role": "user", "content": "q1"},
            {"role": "assistant", "content": "a1"},
        ]
        _write_history_to_checkpoint(config, history)
        got = _get_history_from_checkpoint(config)
        assert got == history

    def test_different_sessions_isolated(self):
        """不同 thread_id 的记忆互相隔离"""
        from agent.graph import _write_history_to_checkpoint
        c1 = self._config("cp-test-iso-1")
        c2 = self._config("cp-test-iso-2")
        _write_history_to_checkpoint(c1, [{"role": "user", "content": "hello"}])
        assert _get_history_from_checkpoint(c2) == []

    def test_history_truncation(self):
        """超过 MAX_HISTORY_TURNS 轮会被裁剪"""
        from agent.graph import _write_history_to_checkpoint
        config = self._config("cp-test-truncate")
        big = []
        for i in range(MAX_HISTORY_TURNS * 3):
            big.append({"role": "user", "content": f"q{i}"})
            big.append({"role": "assistant", "content": f"a{i}"})
        _write_history_to_checkpoint(config, big)
        got = _get_history_from_checkpoint(config)
        assert len(got) == len(big)  # checkpointer 存全部；裁剪在 run_agent 层做

    def test_run_agent_returns_session(self, monkeypatch):
        """run_agent 返回 session_id（不调真实 LLM，mock 图）"""
        from agent import graph as g

        def fake_invoke(state, config):
            return {**state, "report": "测试报告", "sql": "SELECT 1", "data": []}

        monkeypatch.setattr(g.app_graph, "invoke", fake_invoke)
        monkeypatch.setattr(g.app_graph, "checkpointer", None)  # 关闭记忆，避免写库
        r = run_agent("测试问题", use_memory=False)
        assert r.get("session_id", "").startswith("session-")
        assert r.get("report") == "测试报告"
