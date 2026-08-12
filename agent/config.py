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
    max_iterations: int = 10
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
