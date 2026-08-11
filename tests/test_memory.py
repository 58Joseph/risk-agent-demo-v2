"""会话记忆模块单元测试"""
import pytest
from agent.memory import ConversationMemory, format_history_for_prompt, get_memory


class TestConversationMemory:
    """测试内存会话记忆"""

    def test_get_history_empty_for_new_session(self):
        mem = ConversationMemory(max_turns=3)
        assert mem.get_history("nonexistent") == []

    def test_add_and_get_turn(self):
        mem = ConversationMemory(max_turns=3)
        mem.add_turn("s1", "上月欺诈交易有多少笔", "上月共有 26 笔欺诈交易")
        history = mem.get_history("s1")
        assert len(history) == 2
        assert history[0] == {"role": "user", "content": "上月欺诈交易有多少笔"}
        assert history[1]["role"] == "assistant"
        assert "26" in history[1]["content"]

    def test_sessions_isolated(self):
        mem = ConversationMemory(max_turns=3)
        mem.add_turn("s1", "q1", "a1")
        mem.add_turn("s2", "q2", "a2")
        assert len(mem.get_history("s1")) == 2
        assert len(mem.get_history("s2")) == 2

    def test_history_truncation(self):
        """超过 max_turns 轮后应裁剪，只保留最近 N 轮"""
        mem = ConversationMemory(max_turns=2)
        for i in range(5):
            mem.add_turn("s1", f"q{i}", f"a{i}")
        history = mem.get_history("s1")
        # max_turns=2 -> 最多保留 2*2=4 条
        assert len(history) == 4
        # 应保留最后两轮
        assert history[0]["content"] == "q3"
        assert history[-1]["content"] == "a4"

    def test_last_n(self):
        mem = ConversationMemory(max_turns=5)
        for i in range(4):
            mem.add_turn("s1", f"q{i}", f"a{i}")
        # last_n=2 -> 最近 2 轮 = 4 条
        recent = mem.get_history("s1", last_n=2)
        assert len(recent) == 4
        assert recent[0]["content"] == "q2"

    def test_clear(self):
        mem = ConversationMemory(max_turns=3)
        mem.add_turn("s1", "q", "a")
        mem.clear("s1")
        assert mem.get_history("s1") == []
        assert not mem.has_history("s1")

    def test_global_singleton(self):
        assert get_memory() is get_memory()


class TestFormatHistory:
    """测试历史格式化"""

    def test_format_basic(self):
        history = [
            {"role": "user", "content": "上月欺诈交易有多少笔"},
            {"role": "assistant", "content": "上月共有 26 笔欺诈交易"},
        ]
        text = format_history_for_prompt(history)
        assert "[用户] 上月欺诈交易有多少笔" in text
        assert "[助手] 上月共有 26 笔欺诈交易" in text

    def test_format_empty(self):
        assert format_history_for_prompt([]) == ""

    def test_format_truncates_long_content(self):
        history = [{"role": "assistant", "content": "x" * 500}]
        text = format_history_for_prompt(history)
        assert len(text) < 400
        assert "..." in text
