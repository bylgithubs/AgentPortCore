from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AGENTMESH_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    DB_URL: str = "postgresql+asyncpg://agentmesh:agentmesh@localhost:5432/agentmesh"
    DB_POOL_SIZE: int = 20
    DB_MAX_OVERFLOW: int = 10

    PROCESS_ROLE: str = "api"
    SCHEDULER_MODE: str = "distributed"
    WORKER_ID: str = "worker-default"

    LEASE_TTL_SECONDS: int = 60
    HEARTBEAT_INTERVAL_SECONDS: int = 30
    RECONCILE_INTERVAL_SECONDS: int = 60
    MAX_RETRIES: int = 2

    LLM_PROVIDER: str = "openai"
    LLM_API_KEY: str = ""
    LLM_MODEL: str = "deepseek-v4.1-flash"
    LLM_BASE_URL: str = ""

    LOG_LEVEL: str = "INFO"
    OTEL_ENABLED: bool = False
    OTEL_ENDPOINT: str = "http://localhost:4317"
    METRICS_ENABLED: bool = True

    EVENT_BUS_BACKEND: str = "pg_persist"

    ENGINE_URL: str = "http://localhost:8001"
    ENGINE_SLUG: str = "langgraph_pg"

    ENGINES_MAP: dict[str, str] = {
        "langgraph_pg": "http://localhost:8001",
        "deepagents": "http://localhost:8003",
    }
    DEFAULT_ENGINE_SLUG: str = "langgraph_pg"


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings