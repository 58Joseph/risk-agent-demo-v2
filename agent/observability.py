"""
可观测性模块 - Python logging + Langfuse Agent追踪
记录每个节点的开始/结束/耗时，支持Langfuse全链路可观测
"""
import logging
import sys
import time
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
