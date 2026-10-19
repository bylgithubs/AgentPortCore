from pydantic_settings import BaseSettings, SettingsConfigDict


class DeepAgentsSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DEEPAGENTS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    LLM_PROVIDER: str = "openai"
    LLM_API_KEY: str = ""
    LLM_MODEL: str = "deepseek-v4.1-flash"
    LLM_BASE_URL: str = ""

    DEFAULT_AGENT_SLUG: str = "simple-chat"
    MAX_RUN_TOKENS: int = 4096


_settings: DeepAgentsSettings | None = None


def get_deepagents_settings() -> DeepAgentsSettings:
    global _settings
    if _settings is None:
        _settings = DeepAgentsSettings()
    return _settings