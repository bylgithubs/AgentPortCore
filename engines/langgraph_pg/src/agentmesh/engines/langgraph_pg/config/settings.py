from pydantic_settings import BaseSettings, SettingsConfigDict


class EngineSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AGENTMESH_ENGINE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    SLUG: str = "langgraph_pg"
    PG_NOTIFY_NEW_RUN_CHANNEL: str = "lg_pg_new_run"
    PG_NOTIFY_RUN_EVENT_CHANNEL: str = "lg_pg_run_event"
    SCHEMA: str = "langgraph_pg"
    DEFAULT_QUEUE_CAPACITY: int = 1024
    EVENT_STREAM_THROTTLE_MS: int = 100
    EVENT_BUS_SEQ_OFFSET: int = 0


_engine_settings: EngineSettings | None = None


def get_engine_settings() -> EngineSettings:
    global _engine_settings
    if _engine_settings is None:
        _engine_settings = EngineSettings()
    return _engine_settings
