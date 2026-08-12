"""语义缓存（Phase 8）- 相似问题直接命中返回，省 token + 提速

原理：
- 用 bge-small-zh 把用户问题编码成向量（复用 table_index 的 embedding 单例）
- 与缓存里历史问题的向量做余弦相似度，超过阈值即命中，直接返回历史结果
- TTL 过期：时间窗口类查询（"上月""最近7天"）结果会随数据变化，超过有效期强制失效
- 持久化：JSON 文件（含向量），跨进程共享

设计取舍：
- 命中返回的是"当时生成的结果"，所以 TTL 是硬性要求（防陈旧数据）
- Eval 跑分时通过 run_agent(use_cache=False) 关闭，保证每次都真实跑 LLM
"""
import json
import os
import time
import threading
import numpy as np

from agent.config import settings
from agent.table_index import _get_embedding_function
from agent.observability import logger

_path = settings.cache_path
if not os.path.isabs(_path):
    _path = os.path.join(os.path.dirname(__file__), "..", _path)

_lock = threading.RLock()
_entries: list[dict] | None = None  # [{query, embedding, result, token_used, ts}]


def _load():
    """懒加载缓存（进程内单次读取，写入时落盘）"""
    global _entries
    if _entries is None:
        _entries = []
        if os.path.exists(_path):
            try:
                with open(_path, "r", encoding="utf-8") as f:
                    _entries = json.load(f)
                logger.info(f"[semantic_cache] 加载 {len(_entries)} 条缓存")
            except Exception as e:
                logger.warning(f"[semantic_cache] 缓存文件损坏，重新开始: {e}")
                _entries = []


def _save():
    with open(_path, "w", encoding="utf-8") as f:
        json.dump(_entries, f, ensure_ascii=False)


def _embed(query: str) -> list[float]:
    """计算 query 向量（复用 bge-small-zh 单例，首次加载 ~1-2s，之后秒级）"""
    fn = _get_embedding_function()
    return fn([query])[0]


def _cosine(a: list[float], b: list[float]) -> float:
    a = np.asarray(a, dtype=np.float32)
    b = np.asarray(b, dtype=np.float32)
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


def query_semantic_cache(query: str, threshold: float | None = None):
    """查缓存：命中返回 (result, similarity, saved_tokens)，未命中返回 (None, 0, 0)"""
    _load()
    threshold = settings.cache_threshold if threshold is None else threshold
    if not _entries:
        return None, 0.0, 0

    emb = _embed(query)
    now = time.time()
    best, best_sim = None, 0.0
    for e in _entries:
        # TTL 过期条目跳过（不删，写入时清理）
        if now - e.get("ts", 0) > settings.cache_ttl_seconds:
            continue
        sim = _cosine(emb, e["embedding"])
        if sim > best_sim:
            best_sim, best = sim, e

    if best is not None and best_sim >= threshold:
        return best["result"], round(best_sim, 4), best.get("token_used", 0)
    return None, round(best_sim, 4), 0


def _sanitize_result(result: dict) -> dict:
    """清洗 result 为 JSON 安全子集（只保关键字段，剔除不可序列化的）"""
    out = {}
    for k in ("resolved_query", "intent", "selected_tables", "sql",
              "data", "analysis", "report", "error"):
        if k in result:
            out[k] = result[k]
    try:
        json.dumps(out, ensure_ascii=False)
    except (TypeError, ValueError):
        # 最常见元凶是 data（mock/特殊类型），剔除后仍失败则降级为纯文本
        out.pop("data", None)
        out.pop("analysis", None)
        try:
            json.dumps(out, ensure_ascii=False)
        except (TypeError, ValueError):
            return {"report": str(result.get("report", "")), "sql": str(result.get("sql", ""))}
    return out


def save_to_cache(query: str, result: dict, token_used: int = 0):
    """写入缓存（上限截断 + 清理过期条目）；失败不阻塞业务"""
    try:
        _load()
        emb = _embed(query)
        clean = _sanitize_result(result)
        with _lock:
            # 同 query 已存在则更新（避免重复堆积）
            for e in _entries:
                if e["query"] == query:
                    e.update({"embedding": emb, "result": clean,
                              "token_used": token_used, "ts": time.time()})
                    _save()
                    return
            _entries.append({
                "query": query, "embedding": emb, "result": clean,
                "token_used": token_used, "ts": time.time(),
            })
            # 上限截断 + 清过期
            now = time.time()
            _entries[:] = [e for e in _entries if now - e.get("ts", 0) <= settings.cache_ttl_seconds]
            if len(_entries) > settings.cache_max_entries:
                _entries[:] = _entries[-settings.cache_max_entries:]
            _save()
    except Exception as e:
        logger.warning(f"[semantic_cache] 写入失败（不影响主流程）: {e}")


def get_cache_stats() -> dict:
    """缓存统计（面试展示用）：条数/命中阈值/TTL"""
    _load()
    return {
        "entries": len(_entries),
        "threshold": settings.cache_threshold,
        "ttl_seconds": settings.cache_ttl_seconds,
        "path": _path,
    }
