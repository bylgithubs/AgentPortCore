from pydantic_settings import BaseSettings, SettingsConfigDict


class ProductASettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AGENTPORTCORE_PRODUCT_A_",
        env_file=".env",
        extra="ignore",
    )

    SCHEMA: str = "product_a"
    ENABLE_KNOWLEDGE: bool = False
