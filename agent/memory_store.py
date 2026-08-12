"""
agent/memory_store.py - 跨会话长期记忆（LangGraph Store + SQLite 持久化）

Phase 7：自建跨会话记忆
- 与 checkpointer（会话级 thread 状态）区分：store 是跨会话事实记忆
- 记住用户偏好：业务域、常用过滤条件、关注指标、语言风格
- 写入 = LLM 抽取 + Store.put；召回 = Store.search（语义）

验收: 新 session 里问"我上次关注的指标是什么"，能答出
"""
import json
import sqlite3
import threading
import logging

from langgraph.store.sqlite import SqliteStore

logger = logging.getLogger("risk-agent")

# 记忆命名空间：("user_prefs",) 下按 key 存每个用户的偏好
_NAMESPACE = ("user_prefs",)

# 全局单例
_store = None
_lock = threading.Lock()


def get_store() -> SqliteStore:
    """获取全局 SqliteStore 单例（SQLite 持久化，跨会话/跨重启）
    注意: 连接必须 isolation_level=None（autocommit 模式）——
    否则 put 后事务未提交，后续 search 会报 cannot start a transaction
    """
    global _store
    if _store is None:
        with _lock:
            if _store is None:
                conn = sqlite3.connect(
                    "memory_store.db",
                    check_same_thread=False,
                    isolation_level=None,  # autocommit mode（官方推荐）
                )
                _store = SqliteStore(conn)
                logger.info("[memory_store] 跨会话记忆 Store 初始化完成 (memory_store.db)")
    return _store


def save_user_preferences(user_id: str, preferences: list[dict]) -> None:
    """把抽取出的用户偏好写入 Store

    Args:
        user_id: 用户标识（跨会话共享该用户的记忆）
        preferences: [{"domain": "欺诈交易", "filter": "is_fraud=1", "metric": "笔数"}, ...]
    """
    store = get_store()
    # 每个偏好单独存，key = 业务域（语义检索时按 key 命中）
    for pref in preferences:
        domain = pref.get("domain", "general")
        key = f"{user_id}:{domain}"
        try:
            store.put(_NAMESPACE, key, pref)
        except Exception as e:
            logger.warning(f"[memory_store] 写入偏好失败: {e}")


def recall_user_preferences(user_id: str, query: str | None = None, limit: int = 5) -> list[dict]:
    """召回用户的偏好记忆（语义检索）

    Args:
        user_id: 用户标识
        query: 检索语义（如当前问题），None 则返回全部
        limit: 返回条数上限

    Returns:
        偏好列表
    """
    store = get_store()
    try:
        if query:
            items = store.search(
                _NAMESPACE,
                query=f"{user_id} {query}",
                filter={"user_id": user_id} if False else None,  # 简单实现不做 filter
                limit=limit,
            )
        else:
            items = store.search(_NAMESPACE, limit=limit)
        # 过滤出当前用户的（key 前缀匹配）
        results = []
        for item in items:
            try:
                key = item.key
                if key.startswith(f"{user_id}:"):
                    results.append(item.value)
            except Exception:
                continue
        return results
    except Exception as e:
        logger.warning(f"[memory_store] 召回偏好失败: {e}")
        return []


def get_user_preferences(user_id: str) -> list[dict]:
    """精确获取用户全部偏好（不走语义检索）"""
    store = get_store()
    try:
        items = store.search(_NAMESPACE, limit=100)
        return [item.value for item in items if item.key.startswith(f"{user_id}:")]
    except Exception as e:
        logger.warning(f"[memory_store] 读取偏好失败: {e}")
        return []
