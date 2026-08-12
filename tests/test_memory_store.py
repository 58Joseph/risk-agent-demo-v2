"""Phase 7 跨会话记忆测试

验证:
- 偏好写入 SqliteStore 后可召回
- 不同用户记忆隔离
- 记忆问答快速路径（不走 SQL 管线）
"""
import pytest
from agent.graph import _is_memory_query, _answer_from_memory, run_agent


class TestMemoryQueryDetection:
    """记忆问答识别"""

    def test_memory_query_detected(self):
        assert _is_memory_query("我上次关注什么指标")
        assert _is_memory_query("我之前的查询偏好是什么")
        assert _is_memory_query("我常看哪些数据")

    def test_normal_query_not_detected(self):
        assert not _is_memory_query("上月欺诈交易有多少笔")
        assert not _is_memory_query("高风险用户有哪些")


class TestMemoryStore:
    """偏好写入/召回"""

    def test_save_and_recall(self):
        from agent.memory_store import save_user_preferences, get_user_preferences
        # 用唯一 user_id 避免污染其他测试
        uid = "test-user-1"
        save_user_preferences(uid, [{"domain": "欺诈交易", "filter": "上月", "metric": "笔数"}])
        prefs = get_user_preferences(uid)
        assert len(prefs) >= 1
        assert prefs[0]["domain"] == "欺诈交易"

    def test_users_isolated(self):
        from agent.memory_store import save_user_preferences, get_user_preferences
        uid_a, uid_b = "test-iso-a", "test-iso-b"
        save_user_preferences(uid_a, [{"domain": "A域"}])
        prefs_b = get_user_preferences(uid_b)
        assert all("A域" not in p.get("domain", "") for p in prefs_b)


class TestAnswerFromMemory:
    """记忆问答回答"""

    def test_no_memory_returns_guidance(self):
        result = _answer_from_memory("test-nobody-user")
        assert result["report"]
        assert "还没有你的历史偏好" in result["report"]
