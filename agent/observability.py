"""
可观测性模块 - Python logging + Langfuse Agent追踪
记录每个节点的开始/结束/耗时，支持Langfuse全链路可观测
Phase 8: 增加 LLM 调用级 span（token/耗时/成本估算）+ 运行级计数器
"""
import logging
import sys
import time
import uuid
import threading
from logging.handlers import RotatingFileHandler
from agent.config import settings

# 配置日志格式
log_format = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

# 控制台输出
console_handler = logging.StreamHandler(sys.stdout)
console_handler.setFormatter(log_format)

# 文件输出（含日志轮转：单文件最大10MB，保留5个备份）
file_handler = RotatingFileHandler(
    "agent.log", encoding="utf-8", maxBytes=10 * 1024 * 1024, backupCount=5
)
file_handler.setFormatter(log_format)

# 配置 root logger
root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)
root_logger.handlers.clear()
root_logger.addHandler(console_handler)
root_logger.addHandler(file_handler)

logger = logging.getLogger("risk-agent")

# 初始化Langfuse（如配置了key）
langfuse_client = None
try:
    if settings.langfuse_public_key and settings.langfuse_secret_key:
        from langfuse import Langfuse
        langfuse_client = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
        )
        logger.info("Langfuse 可观测性已启用")
    else:
        logger.info("Langfuse 未配置，仅使用本地日志（agent.log）")
except Exception as e:
    logger.warning(f"Langfuse 初始化失败，使用本地日志: {e}")


def get_langfuse():
    """获取Langfuse客户端（可能为None）"""
    return langfuse_client


def log_node_start(node_name: str, state: dict):
    """记录节点开始"""
    query = state.get("query", "")[:50]
    logger.info(f"[节点开始] {node_name} | query={query}")


def log_node_end(node_name: str, result: dict, duration_ms: float = 0):
    """记录节点结束"""
    keys = list(result.keys()) if result else []
    logger.info(f"[节点结束] {node_name} | 耗时={duration_ms:.0f}ms | 输出={keys}")


def log_error(node_name: str, error: Exception):
    """记录错误"""
    logger.error(f"[节点错误] {node_name} | {type(error).__name__}: {error}")


# ============ Phase 8: LLM trace + 成本统计 ============
# 线程局部 trace 上下文（FastAPI 多线程下互不干扰）
_trace_local = threading.local()


def start_trace(name: str, input_data=None):
    """开始一次 agent 运行的 trace（Langfuse 可用时上报，否则仅本地计数）"""
    _trace_local.trace_id = f"run-{uuid.uuid4().hex[:10]}"
    _trace_local.input_tokens = 0
    _trace_local.output_tokens = 0
    _trace_local.llm_calls = 0
    _trace_local.llm_latency_ms = 0.0
    _trace_local.trace = None
    client = get_langfuse()
    if client is not None:
        try:
            _trace_local.trace = client.trace(name=name, input=input_data or {})
            logger.info(f"[trace] {_trace_local.trace_id} 已创建 (Langfuse)")
        except Exception as e:
            logger.warning(f"Langfuse trace 创建失败，仅本地计数: {e}")
    else:
        logger.info(f"[trace] {_trace_local.trace_id} 开始（未配置 Langfuse，仅本地计数）")


def trace_llm_call(node_name: str, prompt, response, latency_ms: float):
    """记录一次 LLM 调用：本地计数 + Langfuse span

    从 response.usage_metadata 提取真实 token 数（langchain-deepseek 支持），
    成本按 config 的价格估算。
    健壮性：mock/异常响应时 token 记 0，不阻塞业务（测试或 LLM 波动场景）
    """
    def _safe_int(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return 0

    usage = getattr(response, "usage_metadata", None) or {}
    in_t = _safe_int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    out_t = _safe_int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
    # start_trace 未调用时（直接调节点函数的测试场景）也要能累计
    _trace_local.input_tokens = getattr(_trace_local, "input_tokens", 0) + in_t
    _trace_local.output_tokens = getattr(_trace_local, "output_tokens", 0) + out_t
    _trace_local.llm_calls = getattr(_trace_local, "llm_calls", 0) + 1
    _trace_local.llm_latency_ms = getattr(_trace_local, "llm_latency_ms", 0.0) + latency_ms

    trace = getattr(_trace_local, "trace", None)
    client = get_langfuse()
    if client is not None and trace is not None:
        try:
            span = trace.span(
                name=f"llm:{node_name}",
                input={"prompt": str(prompt)[:2000]},
            )
            span.end(
                output={"content": str(getattr(response, "content", ""))[:2000]},
                metadata={
                    "latency_ms": round(latency_ms, 1),
                    "input_tokens": in_t,
                    "output_tokens": out_t,
                    "cost_estimate_rmb": round(
                        (in_t / 1000) * settings.llm_input_price_per_1k
                        + (out_t / 1000) * settings.llm_output_price_per_1k,
                        6,
                    ),
                },
            )
        except Exception as e:
            logger.warning(f"Langfuse span 上报失败: {e}")


def get_run_stats() -> dict:
    """返回当前运行的 LLM 统计（token/耗时/成本估算）"""
    in_t = getattr(_trace_local, "input_tokens", 0)
    out_t = getattr(_trace_local, "output_tokens", 0)
    cost = (in_t / 1000) * settings.llm_input_price_per_1k + \
           (out_t / 1000) * settings.llm_output_price_per_1k
    return {
        "trace_id": getattr(_trace_local, "trace_id", "unknown"),
        "llm_calls": getattr(_trace_local, "llm_calls", 0),
        "input_tokens": in_t,
        "output_tokens": out_t,
        "total_tokens": in_t + out_t,
        "llm_latency_ms": round(getattr(_trace_local, "llm_latency_ms", 0.0), 1),
        "cost_estimate_rmb": round(cost, 6),
    }


def end_trace(output=None):
    """结束 trace：flush 到 Langfuse"""
    client = get_langfuse()
    if client is not None:
        try:
            client.flush()
        except Exception:
            pass
