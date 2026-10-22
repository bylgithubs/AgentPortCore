from pydantic_settings import BaseSettings, SettingsConfigDict


class ProductBSettings(BaseSettings):
    """ProductB 知识问答产品配置。

    三层六边形架构 Layer 2 Application Facade 配置。
    对应设计文档规划的 ProductB_Facade: KnowledgePort → AgentD(RAG) → ResponsePort。
    """

    model_config = SettingsConfigDict(
        env_prefix="AGENTPORTCORE_PRODUCT_B_",
        env_file=".env",
        extra="ignore",
    )

    SCHEMA: str = "product_b"
    ENABLE_RAG: bool = True
    DEFAULT_TOP_K: int = 5
