"""
会话记忆模块 - 多轮对话支持

提供线程安全的短期会话记忆：
- 按 session_id 存储对话历史（用户问题 + Agent 报告摘要）
- 历史裁剪：只保留最近 N 轮，防止 LLM 上下文膨胀
- 接口预留：后续可平滑升级为 MySQL / Redis 持久化（跨会话长期记忆）

设计说明：
- 内存实现（进程内），服务重启后历史丢失——演示/开发够用
- 若要跨会话长期记忆，实现同名的 load/add 接口即可替换
"""
import threading
import time
from typing import List, Dict, Optional

from agent.state import ChatTurn

# 默认保留最近对话轮数（每轮 = user + assistant 两条）
DEFAULT_MAX_TURNS = 6


class ConversationMemory:
    """基于内存的会话记忆（线程安全）"""

    def __init__(self, max_turns: int = DEFAULT_MAX_TURNS):
        self._max_turns = max_turns
        # session_id -> {"turns": List[ChatTurn], "updated_at": float}
        self._sessions: Dict[str, Dict] = {}
        self._lock = threading.RLock()

    def _touch(self, session_id: str):
        if session_id in self._sessions:
            self._sessions[session_id]["updated_at"] = time.time()

    def get_history(self, session_id: str, last_n: Optional[int] = None) -> List[ChatTurn]:
        """获取会话历史（最近 last_n 轮，None 表示全部）"""
        with self._lock:
            session = self._sessions.get(session_id)
            if not session:
                return []
            turns = session["turns"]
            if last_n is None:
                return list(turns)
            # last_n 以「轮」计，每轮 2 条（user+assistant）
            return list(turns[-(last_n * 2):])

    def add_turn(self, session_id: str, question: str, answer: str) -> None:
        """追加一轮对话（question + answer 摘要）"""
        with self._lock:
            if session_id not in self._sessions:
                self._sessions[session_id] = {"turns": [], "updated_at": time.time()}
            turns = self._sessions[session_id]["turns"]
            turns.append({"role": "user", "content": question})
            turns.append({"role": "assistant", "content": answer})
            # 裁剪：保留最近 max_turns 轮
            if len(turns) > self._max_turns * 2:
                del turns[: len(turns) - self._max_turns * 2]
            self._touch(session_id)

    def has_history(self, session_id: str) -> bool:
        with self._lock:
            return bool(self._sessions.get(session_id, {}).get("turns"))

    def clear(self, session_id: str) -> None:
        """清空指定会话"""
        with self._lock:
            self._sessions.pop(session_id, None)

    def session_count(self) -> int:
        with self._lock:
            return len(self._sessions)


# 全局会话记忆单例
_memory_instance: Optional[ConversationMemory] = None


def get_memory() -> ConversationMemory:
    """获取全局会话记忆单例"""
    global _memory_instance
    if _memory_instance is None:
        _memory_instance = ConversationMemory()
    return _memory_instance


def format_history_for_prompt(history: List[ChatTurn]) -> str:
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
