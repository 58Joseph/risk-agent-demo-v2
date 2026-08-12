"""应用配置管理 - pydantic-settings 环境变量驱动"""
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Optional


class Settings(BaseSettings):
    """应用配置 - 从.env读取，区分dev/prod"""
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    # DeepSeek
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-chat"

    # MySQL
    mysql_host: str = "localhost"
    mysql_port: int = 3306
    mysql_user: str = "root"
    mysql_password: str = ""
    mysql_database: str = "risk_agent"

    # ChromaDB
    chroma_path: str = "chroma_db"

    # 服务
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    gradio_host: str = "0.0.0.0"
    gradio_port: int = 7860

    # Agent
    # recursion_limit：完整 Reflexion 循环路径约 12 步（7 节点 + repair 最多 3 轮），
    # 取 20 留足余量，避免执行失败重写场景撞 limit（P28）
    max_iterations: int = 20
    llm_temperature: float = 0
    request_timeout: int = 60

    # 连接池
    db_pool_min_size: int = 2
    db_pool_max_size: int = 5

    # Checkpointer（V2 会话记忆持久化）
    checkpoint_enabled: bool = True
    checkpoint_path: str = "checkpoints.db"

    # MCP 工具模式（Phase 6）：agent 走 MCP server 而非直接 import 内部函数
    use_mcp_tools: bool = False

    # Langfuse 可观测性（可选）
    langfuse_public_key: Optional[str] = None
    langfuse_secret_key: Optional[str] = None
    langfuse_host: str = "https://cloud.langfuse.com"

    # 语义缓存（Phase 8）：相似问题直接命中返回，省 token + 提速
    enable_semantic_cache: bool = True
    cache_threshold: float = 0.92      # 余弦相似度阈值，命中判定
    cache_ttl_seconds: int = 900       # 缓存有效期（15 分钟），防时间窗口类查询过期
    cache_max_entries: int = 200       # 缓存条数上限
    cache_path: str = "semantic_cache.json"

    # LLM 成本估算（元 / 1K tokens，可配置；用于 Phase 8 成本统计）
    llm_input_price_per_1k: float = 0.001
    llm_output_price_per_1k: float = 0.002

    # 限流
    rate_limit: str = "10/minute"

    @property
    def mysql_config(self) -> dict:
        """MySQL连接配置dict"""
        return {
            "host": self.mysql_host,
            "port": self.mysql_port,
            "user": self.mysql_user,
            "password": self.mysql_password,
            "database": self.mysql_database,
            "charset": "utf8mb4",
        }


settings = Settings()
