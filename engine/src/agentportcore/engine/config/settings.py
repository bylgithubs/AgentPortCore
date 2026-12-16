from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv


def _find_repo_file(filename: str) -> Path | None:
    """从 settings.py 父链与 cwd 父链向上查找仓库文件.

    兼容: 源码运行任意 cwd (PyCharm 工作目录可能是 engine/src) /
    site-packages 安装 (容器内 __file__ 在 site-packages, 回退到 cwd 父链).
    """
    seen: set[Path] = set()
    candidates: list[Path] = []
    for base in (Path(__file__).resolve(), Path.cwd().resolve()):
        for d in (base, *base.parents):
            if d not in seen:
                seen.add(d)
                candidates.append(d)
    for d in candidates:
        f = d / filename
        if f.is_file():
            return f
    return None


_env_path = _find_repo_file(".env")
_env_local_path = _find_repo_file(".env.local")
_env_snapshot = dict(os.environ)
if _env_path is not None:
    load_dotenv(_env_path)
if _env_local_path is not None:
    load_dotenv(_env_local_path, override=True)
for _k, _v in _env_snapshot.items():
    os.environ[_k] = _v

from pydantic import BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class LLMProviderConfig(BaseModel):
    model: str | None = None
    api_key: SecretStr | None = None
    base_url: str | None = None

    def get_plain_api_key(self) -> str | None:
        """返回明文 API Key（仅在实际调用 LLM 时使用，禁止打印/日志）。"""
        return self.api_key.get_secret_value() if self.api_key else None

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)


class SsoProviderConfig(BaseModel):
    """7.8.1 单个 OIDC/OAuth2 SSO provider 配置."""

    client_id: str
    client_secret: SecretStr
    discovery_url: str | None = Field(
        default=None,
        description="OIDC discovery endpoint (如 https://idp/.well-known/openid-configuration); 配置后自动发现端点",
    )
    authorize_url: str | None = None
    access_token_url: str | None = None
    userinfo_url: str | None = None
    scopes: list[str] = Field(default_factory=lambda: ["openid", "email", "profile"])
    tenant_id: str = Field(default="global", description="该 provider 登录用户归属租户")
    default_role: str = Field(default="member", description="该 provider 新建用户默认角色")

    def get_plain_client_secret(self) -> str:
        return self.client_secret.get_secret_value()


def _default_llm_providers() -> dict[str, LLMProviderConfig]:
    return {
        "deepseek": LLMProviderConfig(
            model="deepseek-chat",
            api_key=None,
            base_url="https://api.deepseek.com",
        ),
        "dashscope": LLMProviderConfig(
            model="deepseek-v4.1-flash",
            api_key=None,
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        ),
        "openai": LLMProviderConfig(
            model="gpt-4o-mini",
            api_key=None,
        ),
        "ollama": LLMProviderConfig(
            model="qwen2.5:7b",
            base_url="http://localhost:11434",
        ),
    }


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(_env_path) if _env_path is not None else None, env_file_encoding="utf-8", env_prefix="AGENTPORTCORE_", extra="ignore")

    # ── Database ──────────────────────────────────────────────────────
    database_url: str = Field(default="postgresql+asyncpg://agentportcore:agentportcore@localhost:5432/agentportcore")
    database_pool_size: int = Field(default=20)
    database_max_overflow: int = Field(default=10)
    database_pool_pre_ping: bool = Field(default=True)
    database_pool_recycle_seconds: int = Field(default=1800)
    database_statement_timeout_ms: int = Field(default=30000)
    redis_url: str | None = Field(default="redis://localhost:6379", description="Redis URL — 缓存/熔断/PubSub 失效广播, None/空则禁用")

    # ── Blackboard ────────────────────────────────────────────────
    blackboard_max_snapshot_bytes: int = Field(
        default=1_048_576,
        description="export_for_isolated_node 快照大小上限 (字节), 默认 1MB",
    )

    # ── App / Server ──────────────────────────────────────────────────
    app_env: Literal["dev", "local", "test", "staging", "prod"] = Field(
        default="dev",
        description="运行环境: dev/local/test/staging 允许调试降级开关; prod 下安全弱配置将拒绝启动",
    )
    # ── 开发环境降级开关 (仅 dev/local/test/staging 生效, prod 强制忽略并拒绝启动, 7.20) ──
    dev_fail_open: bool = Field(
        default=False,
        description="开发态 fail-open 降级: 授权上游异常/SpiceDB 不可达时降级放行并告警. "
        "仅 dev/local/test/staging 生效; prod 下强制 false, 显式开启将拒绝启动 (7.7.6 / 7.20.2)",
    )
    dev_authz_deny_pg_recheck: bool = Field(
        default=False,
        description="开发态误 deny 兜底: authz-service 正常返回 deny 但 postgres 影子返回 allow 时, "
        "以 PG 为准放行 (用于本地 authz 数据同步窗口的误 deny). 仅 dev/local/test/staging 生效; "
        "prod 下 authz 必须权威, 显式开启将拒绝启动 (7.20)",
    )
    dev_preset_accounts: bool = Field(
        default=True,
        description="开发态预置账号 (admin123/admin123, user123/user123). "
        "仅 dev/local/test/staging 生效; prod 下不创建, 且启动时检测遗留弱口令账号将告警 (7.20.3)",
    )
    dev_skip_production_assertions: bool = Field(
        default=False,
        description="开发态跳过 prod 启动安全断言 (仅用于本地调试 prod 配置). "
        "真正的 prod 环境 (APP_ENV=prod) 下此开关被忽略 (7.20.5)",
    )
    app_host: str = Field(default="0.0.0.0")
    app_port: int = Field(default=5050)
    cors_origins: str = Field(
        default="*",
        description="Comma-separated list of allowed CORS origins, or '*' for dev wildcard.",
    )
    cors_strict_production: bool = Field(
        default=False,
        description="生产模式 CORS 严格校验：开启后 cors_origins='*' 将被拒绝，必须配置具体域名",
    )
    # ── Rate Limiting (API 网关级) ─────────────────────────────
    rate_limit_enabled: bool = Field(
        default=False,
        description="启用全局 IP rate limiting middleware（生产建议开启）",
    )
    rate_limit_default_rpm: int = Field(
        default=120, ge=10, le=10000,
        description="每个 IP 每分钟默认请求数上限（RPM）",
    )
    rate_limit_redis_url: str = Field(
        default="",
        description="Rate limiting Redis URL（分布式部署时必填；为空则用内存 token-bucket）",
    )

    sandbox_mode: Literal["local", "docker"] = Field(default="local")
    log_level: str = Field(default="INFO")
    process_role: Literal["api", "worker", "all"] = Field(default="all")

    # ── Runtime / Scheduler ────────────────────────────────────────────
    scheduler_mode: Literal["local", "distributed"] = Field(default="distributed")
    distributed_backend: Literal["postgres_listen", "redis"] = Field(default="postgres_listen")
    task_queue_concurrency: int = Field(default=8)
    reconciliation_interval_seconds: int = Field(default=30)

    # ── Run Lifecycle ─────────────────────────────────────────────────
    run_lease_seconds: int = Field(default=120)
    run_heartbeat_seconds: int = Field(default=30)
    run_heartbeat_max_failures: int = Field(default=2)
    run_heartbeat_retry_base_seconds: float = Field(default=1.0)
    run_heartbeat_max_consecutive_failures: int = Field(default=3)
    run_cancel_poll_seconds: float = Field(default=0.2)
    run_durable_cancel_poll_seconds: float = Field(default=1.0)
    run_timeout_seconds: int = Field(default=1800)

    # ── Concurrency / Quota ───────────────────────────────────────────
    max_parallel_runs: int = Field(default=16)
    max_subagent_depth: int = Field(default=3)
    max_concurrent_runs_per_user: int = Field(default=8)
    max_tokens_per_run: int = Field(default=200_000)
    dag_wave_concurrency: int = Field(default=4)

    # ── Tenant ─────────────────────────────────────────────────────────
    tenant_mode: Literal["single", "multi"] = Field(default="single")
    max_projects_per_user: int = Field(default=100)
    max_kbs_per_project: int = Field(default=50)
    schema_isolation_enabled: bool = Field(default=True)
    product_schemas: list[str] = Field(default_factory=lambda: ["agentportcore", "product_a"])
    # 7.6.1 PG RLS 全链路: session 工厂自动从 ContextVar 注入 app.current_tenant/current_user
    rls_auto_inject_enabled: bool = Field(
        default=True,
        description="7.6.1 DB session 自动注入租户/用户 RLS 上下文 (HTTP 请求经中间件已有 current_tenant, 认证后有 current_user); 无上下文时不注入, 不破坏后台任务",
    )
    # 7.7.5 启动期建 RLS 策略: 默认关闭, 因启用前须确保所有查询路径均注入上下文或授予 BYPASSRLS, 否则无 current_user 的后台查询会返回空
    rls_policies_auto_create: bool = Field(
        default=False,
        description="7.7.5 启动期自动创建 RLS 策略 (默认关); 启用前置: 全路径注入上下文或后台账号 BYPASSRLS, 否则会导致无上下文查询返回空; prod 下创建失败将中止启动",
    )

    # ── Auth (JWT + Argon2id) ──────────────────────────────────────
    jwt_secret: str = Field(
        default="change-me-in-production-please-use-a-long-random-string",
        description="JWT 签名密钥，生产环境必须通过环境变量覆盖",
    )
    jwt_algorithm: str = Field(default="HS256", description="JWT 签名算法")
    jwt_access_expire_minutes: int = Field(
        default=60,
        ge=1,
        description="Access Token 过期时间（分钟），默认 60 分钟 (7.8.4 缩短暴露窗口，配合 refresh token 续期)",
    )
    jwt_refresh_expire_days: int = Field(
        default=7,
        ge=1,
        description="Refresh Token 过期时间（天）",
    )
    # ── KMS / 密钥轮换 (7.10) ──────────────────────────────────────
    secret_master_key: SecretStr | None = Field(
        default=None,
        description="Fernet 主密钥 (base64 url-safe 32B), 用于加密落盘敏感字段; prod 缺失将拒绝启动",
    )
    secret_manager_impl: str = Field(
        default="local",
        description="7.10 密钥管理适配器: local(默认 Fernet) | kms(云 KMS, 需 register_secret_manager_adapter 注册具体实现); 未注册选中将 fail-close",
    )
    jwt_active_kid: str | None = Field(
        default=None,
        description="当前签发 JWT 使用的 kid; 为空时使用 jwt_secret 且不携带 kid (向后兼容)",
    )
    jwt_keys: dict[str, str] = Field(
        default_factory=dict,
        description="JWT 多密钥轮换表 {kid: secret}; 解码时按 token header 的 kid 选取, 未命中回退 jwt_secret",
    )
    service_token_max_ttl_seconds: int = Field(
        default=3600,
        ge=60,
        description="7.7.7 服务账号令牌最大 TTL (秒), 强制 ≤1h 上限",
    )
    service_token_default_ttl_seconds: int = Field(
        default=900,
        ge=60,
        description="7.7.7 服务账号令牌默认 TTL (秒)",
    )
    argon2_time_cost: int = Field(default=3, ge=1, description="Argon2id 时间成本")
    argon2_memory_cost: int = Field(default=65536, ge=1024, description="Argon2id 内存成本（KB）")
    argon2_parallelism: int = Field(default=4, ge=1, description="Argon2id 并行度")
    password_min_length: int = Field(default=8, ge=6, description="密码最小长度")
    allow_public_registration: bool = Field(
        default=False,
        description="是否允许公开注册，默认关闭 (7.8.3)：仅 SSO 或管理员邀请可创建账号；dev/local 可设 AGENTPORTCORE_ALLOW_PUBLIC_REGISTRATION=true 临时开启",
    )
    # ── 开发态降级开关 (7.8.6 / 7.20, 仅 dev/local/test 生效, prod 开启将拒绝启动) ──
    dev_skip_mfa: bool = Field(
        default=False,
        description="7.8.6 开发态跳过 MFA 校验 (仅 dev/local/test 生效); prod 开启将拒绝启动",
    )
    dev_fixed_token: str | None = Field(
        default=None,
        description="7.8.6 开发态固定 token 直接鉴权 (仅 dev/local/test 生效); prod 配置将拒绝启动",
    )

    # ── SSO (7.8.1, OAuth2/OIDC via Authlib) ─────────────────────────
    sso_enabled: bool = Field(default=False, description="启用 SSO 登录 (需配置 sso_providers)")
    sso_callback_base_url: str = Field(
        default="",
        description="SSO 回调外部可访问基址 (如 https://api.example.com); 为空则从请求 Host 推断",
    )
    sso_providers: dict[str, SsoProviderConfig] = Field(
        default_factory=dict,
        description="SSO provider 配置, key 为 provider 名称 (如 okta/google), 路由 /auth/sso/{provider}; 环境变量传 JSON: AGENTPORTCORE_SSO_PROVIDERS='{...}'",
    )

    # ── Passkey / WebAuthn (7.8.7) ───────────────────────────────────
    passkey_rp_name: str = Field(default="AgentPortCore", description="WebAuthn RP 展示名")
    passkey_rp_id: str | None = Field(default=None, description="WebAuthn RP ID; 为空则从请求 Host 推导 (如 localhost); prod 建议显式配置")
    passkey_allowed_origins: list[str] = Field(
        default_factory=list,
        description="WebAuthn 允许的 origin 白名单; 空列表信任请求 Origin (仅 dev/local); prod 必须显式配置, 否则拒绝",
    )
    # ── 验证码 (短信/邮箱) ────────────────────────────────────────
    verification_code_length: int = Field(default=6, ge=4, le=8, description="验证码位数")
    verification_code_expire_seconds: int = Field(
        default=300, ge=60, le=1800, description="验证码过期时间（秒），默认 5 分钟"
    )
    verification_code_max_attempts: int = Field(
        default=5, ge=1, le=20, description="单条验证码最大验证尝试次数"
    )
    verification_code_daily_limit: int = Field(
        default=10, ge=1, le=100, description="同一手机号/邮箱每日发送上限"
    )
    verification_code_resend_interval: int = Field(
        default=60, ge=10, le=600, description="同一目标重发间隔（秒），默认 60 秒"
    )
    sms_provider: str = Field(
        default="log", description="短信服务商: log(开发模式打印日志) / aliyun / tencent"
    )
    email_verification_enabled: bool = Field(
        default=True, description="是否启用邮箱验证码"
    )

    # ── LLM ───────────────────────────────────────────────────────────
    default_llm_provider: str = Field(default="dashscope")
    llm_providers: dict[str, LLMProviderConfig] = Field(default_factory=_default_llm_providers)
    default_llm_fallback_chain: list[str] = Field(default_factory=list)
    default_llm_model: str = Field(default="deepseek-v4.1-flash", description="默认 LLM model — prepare_runtime_context 动态配置来源")
    default_llm_temperature: float = Field(default=0.7, ge=0.0, le=2.0, description="默认 temperature — prepare_runtime_context 动态配置来源")
    default_llm_max_tokens: int = Field(default=4096, ge=64, le=131072, description="默认 max_tokens — prepare_runtime_context 动态配置来源")
    app_timezone: str = Field(
        default="Asia/Shanghai",
        description="应用时区 (IANA, 如 Asia/Shanghai)。用于: ①注入 LLM system_prompt 的当前时间; "
        "②沙箱容器 TZ 环境变量。设错会导致模型回答日期/时间偏差一天。可用 env AGENTPORTCORE_APP_TIMEZONE 覆盖。",
    )

    @model_validator(mode="after")
    def _inject_provider_api_keys_from_env(self) -> Settings:
        env_map = {
            "dashscope": "DASHSCOPE_API_KEY",
            "deepseek": "DEEPSEEK_API_KEY",
            "openai": "OPENAI_API_KEY",
            "anthropic": "ANTHROPIC_API_KEY",
        }
        for name, env_var in env_map.items():
            key = os.environ.get(env_var)
            if key and name in self.llm_providers and self.llm_providers[name].api_key is None:
                self.llm_providers[name] = self.llm_providers[name].model_copy(update={"api_key": SecretStr(key) if key else None})
        legacy = os.environ.get("KNOWLEDGE_TRUSTED_UIDS") or os.environ.get("AGENTPORTCORE_KNOWLEDGE_TRUSTED_UIDS")
        if legacy:
            import logging

            logging.getLogger(__name__).warning(
                "[settings] 检测到已弃用配置 KNOWLEDGE_TRUSTED_UIDS, 已迁移到 internal_service_uids (7.7.3); 请尽快更新配置"
            )
            migrated = [x.strip() for x in legacy.split(",") if x.strip()]
            self.internal_service_uids = list(dict.fromkeys([*self.internal_service_uids, *migrated]))
        return self

    # ── Protocol: MCP ──────────────────────────────────────────────────
    mcp_enabled: bool = Field(default=True)
    mcp_server_port: int = Field(default=5051)
    mcp_server_transport: Literal["streamable_http", "sse", "stdio"] = Field(default="streamable_http")
    mcp_server_auth_required: bool = Field(
        default=True,
        description="MCP HTTP 端点是否强制认证 (fail-close 默认开启; 本地联调可设 AGENTPORTCORE_MCP_SERVER_AUTH_REQUIRED=false)",
    )
    mcp_api_key_default_role: str = Field(
        default="member",
        description="7.8.8 外部 MCP client 经 X-API-Key 认证后，用于派生 MCP 工具作用域的默认角色 (member=标准读写, viewer=只读)",
    )
    mcp_agent_addressing_enabled: bool = Field(default=True)

    # ── Protocol: A2A ──────────────────────────────────────────────────
    a2a_enabled: bool = Field(default=True)
    a2a_endpoint_base: str = Field(default="http://localhost:5050")
    a2a_trace_context_enabled: bool = Field(default=True)

    # ── Protocol: AG-UI ───────────────────────────────────────────────
    agui_enabled: bool = Field(default=True)
    agui_standardize_events: bool = Field(default=True)

    # ── Protocol: Federation ──────────────────────────────────────────
    federation_auth_enabled: bool = Field(default=False)
    federation_enabled: bool = Field(default=False)
    federation_delegation_enabled: bool = Field(default=False)
    federation_endpoints: list[str] = Field(default_factory=list)
    federation_engine_id: str = Field(default="local_default", description="本引擎唯一标识, Federation 签名头 X-Engine-ID 注入")
    federation_secret_key: str | None = Field(default=None, description="Federation HMAC-SHA256 签名密钥, 所有引擎必须共享")
    federation_pair_secrets: dict[str, str] = Field(
        default_factory=dict,
        description="7.10 Federation 按对密钥: {engine_id: shared_secret}, 优先级高于全局 federation_secret_key",
    )

    # ── Observability: Tracing ────────────────────────────────────────
    otel_exporter: Literal["none", "jaeger", "otlp", "console"] = Field(default="none")
    step_trace_enabled: bool = Field(default=True)
    step_trace_ietf_export: bool = Field(default=True)
    otel_step_span_export: bool = Field(default=True)

    # ── Observability: Metrics ─────────────────────────────────────────
    metrics_enabled: bool = Field(default=True)
    metrics_prometheus_export: bool = Field(default=True)

    # ── Observability: Langfuse ────────────────────────────────────────
    langfuse_enabled: bool = Field(default=True)
    langfuse_public_key: str | None = Field(default=None)
    langfuse_secret_key: SecretStr | None = Field(default=None, description='Secret — auto-masked in repr()')
    langfuse_base_url: str = Field(default="http://localhost:3001")
    langfuse_project_id: str | None = Field(default=None, description="Langfuse project id, 用于生成 trace deep link; 未配置时回退到 Langfuse trace 列表")

    # ── Observability: Cross-System Deep Links ─────────────────────────
    grafana_base_url: str = Field(default="http://localhost:3000", description="Grafana 访问基址, 用于生成 Tempo trace 跳转链接")
    admin_console_base_url: str = Field(default="http://localhost:5173", description="admin-console 前端基址, 用于生成自研审计面板 run 详情跳转链接")

    # ── Agent Router ──────────────────────────────────────────────────
    router_strategy: Literal["heuristic", "embedding", "hybrid"] = Field(default="hybrid")
    router_embedding_weight: float = Field(default=0.6)
    router_keyword_weight: float = Field(default=0.4)
    router_rerank_enabled: bool = Field(default=True)

    # ── Swarm (LangGraph Command.PARENT Handoff) ──────────────────
    # 架构说明：项目唯一主路径为「双态编排架构」——MainSkeletonRunner plan 节点
    # 四级阶梯裁决（tier1 缓存 → tier2 模板 → tier3 Swarm 动态编排 → tier4 保底模板）。
    # swarm_mode 控制 Swarm 作为 tier3 执行载体的启用方式，不是绕过裁决的旁路。
    swarm_mode: Literal["off", "shadow", "canary", "on"] = Field(
        default="on",
        description="Swarm 启用方式: off=禁用; on=全量生效(默认, 双态编排主路径); "
        "canary=按百分比灰度; shadow=双轨对比. canary/shadow 需同时开启 swarm_gray_enabled 才生效",
    )
    swarm_gray_enabled: bool = Field(
        default=False,
        description="编排架构灰度总开关: 默认 False=关闭 canary/shadow 灰度, 统一走双态编排主路径; "
        "置 True 后 canary/shadow 模式才实际生效(灰度功能代码保留, 供以后使用)",
    )
    swarm_canary_percent: int = Field(
        default=10,
        ge=0,
        le=100,
        description="canary 模式下触发 swarm 的流量百分比 (0-100). 基于 thread_id hash 均匀分布.",
    )
    swarm_system_prompt: str = Field(default="", description="Swarm 编排层 system_prompt — 留空则 route_node 不用额外 prompt")
    swarm_default_agent: str = Field(default="chatbot", description="复杂度 simple 时默认路由到此 Agent")

    # ── Phase 1-5 Incremental Switches ───────────────────────────
    enable_llm_complexity: bool = Field(default=True, description="Phase 1: 启用 LLM 复杂度判定补充（默认 True = 纯启发式）")
    enable_instance_selector: bool = Field(default=True, description="Phase 2 Layer B: 启用实例级最佳候选选择")
    enable_llm_node_desc: bool = Field(default=True, description="Phase 2: 启用 LLM 节点 task_description 生成")
    enable_llm_node_assign: bool = Field(default=True, description="Phase 2 Layer C: 启用 LLM 逐节点 Agent 分配")
    enable_llm_replan: bool = Field(default=True, description="Phase 3: 启用 Replanner LLM 语义增强 (S2/S4)")
    enable_runtime_registry: bool = Field(default=True, description="Phase 4: 启用运行时 Agent 能力图谱")
    agent_heartbeat_interval_seconds: int = Field(default=30, ge=5, le=300, description="Phase 4: Agent 心跳上报间隔（秒）")
    enable_plan_memory: bool = Field(default=True, description="Phase 5: 启用 Plan 历史记忆检索")
    plan_memory_retrieval_threshold: float = Field(
        default=0.3, ge=0.0, le=1.0,
        description="Phase 5: PlanMemory 向量相似度召回阈值 (min_similarity)，生产调优范围建议 0.25-0.45",
    )
    pgvector_enabled: bool = Field(default=True, description="Phase 5: 启用 pgvector 后端 (PlanMemory 自动降级)")
    pgvector_connection_url: str | None = Field(default=None, description="pgvector 连接 URL (为空则复用 database_url)")

    # ── Tiered 规划门控（双态编排优先级：缓存 > 模板 >= Swarm）──────
    fixed_template_min_confidence: float = Field(
        default=0.65, ge=0.0, le=1.0,
        description="tier2 固定模板适用的最低复杂度置信度: complexity_confidence 低于此值视为边界模糊, "
        "模板不适用 → 下放 tier3 Swarm 动态编排(扩大 tier3 放权触发面). L1 始终适用模板; 不影响 tier1 缓存命中门槛.",
    )

    # ── Phase 5 Deep: PlanMemory 质量感知 + Plan Adaptation ───────
    plan_memory_quality_weight_enabled: bool = Field(default=True, description="Phase 5 Deep: PlanMemory 质量因子加权排序")
    plan_memory_min_success_rate: float = Field(default=0.3, ge=0.0, le=1.0, description="Phase 5: PlanMemory 召回时过滤低于此成功率的历史 Plan")
    plan_memory_adaptation_enabled: bool = Field(default=True, description="Phase 5: Plan Adaptation 历史基线适配（默认 True, 需 enable_plan_memory=True）")
    plan_memory_plan_adaptation_enabled: bool = Field(default=True, description="Phase 5 Deep: LLM 辅助 Plan Adaptation（默认 True 开关）")
    plan_memory_adaptation_min_similarity: float = Field(default=0.65, ge=0.0, le=1.0, description="Phase 5 Deep: 相似度达此阈值才触发 Plan Adaptation")
    plan_memory_adaptation_max_new_nodes: int = Field(default=3, ge=1, le=10, description="Phase 5 Deep: Adaptation LLM 最多新增节点数")

    # ── Phase 7: LLM Conditional ───────────────────────────────────
    enable_llm_conditional: bool = Field(default=True, description="Phase 7: 启用 LLM 条件分支求值（默认 True 开关）")
    llm_conditional_confidence_threshold: float = Field(default=0.7, ge=0.0, le=1.0, description="Phase 7: LLM 条件求值置信度阈值，低于此值 fallback expression")
    llm_conditional_max_tokens: int = Field(default=512, ge=64, le=2048, description="Phase 7: LLM 条件求值最大输出 token")

    # ── Phase 8: Dynamic Node Append ───────────────────────────────
    replanner_expand_enabled: bool = Field(default=True, description="Phase 8: Replanner S5 Expand 策略开关（默认 True）")
    enable_dynamic_node_manager: bool = Field(default=True, description="Phase 8: DynamicNodeManager 运行时加节点（默认 True）")
    enable_dynamic_node_append: bool = Field(default=True, description="Phase 8: 运行时动态追加节点（默认 True 开关）")
    s5_expand_max_nodes_per_run: int = Field(default=3, ge=1, le=10, description="Phase 8: S5 Expand 单次最多新增节点")
    s5_expand_max_total_nodes: int = Field(default=10, ge=3, le=30, description="Phase 8: 单次 Run 累计动态新增节点上限")

    # ── Phase 9: Meta Cognition ────────────────────────────────────
    enable_meta_cognition: bool = Field(default=True, description="Phase 9: DAG 执行元认知评估（默认 True 开关）")
    enable_meta_cognition_llm: bool = Field(default=True, description="Phase 9: 启用 LLM 驱动的元认知评估增强（默认 True，需先 enable_meta_cognition=True）")
    meta_cognition_interval_waves: int = Field(default=2, ge=1, le=10, description="Phase 9: 每 N wave 评估一次")
    meta_cognition_skip_all_success: bool = Field(default=True, description="Phase 9: 连续成功 wave 自动跳过评估")
    meta_cognition_max_tokens: int = Field(default=1024, ge=128, le=4096, description="Phase 9: Meta-Cognition 输出 token 上限")

    # ── Phase 10: Federation Plan Coordination ─────────────────────
    enable_federated_plan_coordination: bool = Field(default=True, description="Phase 10: 跨引擎 Plan 协作（默认 True 开关）")
    federation_plan_sync_blackboard: bool = Field(default=True, description="Phase 10: 联邦节点结果自动回源引擎 Blackboard 同步")
    federation_circuit_breaker_failure_threshold: int = Field(default=5, ge=1, le=20, description="Phase 10: Federation per-engine 熔断阈值")

    # ── Phase 11: Supervisor Loop Planner ───────────────────────
    enable_supervisor_loop: bool = Field(
        default=False,
        description="[DEPRECATED 2026-11-05] Phase 11 SupervisorLoop 已删除. 反思由主路径 self_reflection 循环驱动",
    )
    supervisor_max_iterations: int = Field(
        default=8, ge=3, le=20,
        description="Phase 11: Supervisor 循环最大迭代次数",
    )
    supervisor_max_replans_per_run: int = Field(
        default=5, ge=1, le=15,
        description="Phase 11: 单次 Run 最多允许的 replan 次数",
    )
    supervisor_llm_decision_enabled: bool = Field(
        default=False,
        description="Phase 11: Supervisor 节点启用 LLM 驱动决策（False=规则引擎硬编码）",
    )
    supervisor_timeout_ms: int = Field(
        default=1800000, ge=60000, le=7200000,
        description="Phase 11: 单次 Supervisor 循环超时（ms）",
    )

    # ── Phase 12: Batch Replanner ───────────────────────────────
    enable_batch_replanner: bool = Field(
        default=True,
        description="Phase 12: 启用批量并行 Replanner（默认 True）. Phase 12 独立于已删除的 Phase 11 SupervisorLoop, 由 dag_exec_v2 直接调用",
    )
    batch_replanner_max_parallel_groups: int = Field(
        default=4, ge=1, le=10,
        description="Phase 12: 单次 batch replan 最大并行组数",
    )
    batch_replanner_conflict_resolution: Literal["fail", "latest_wins", "merge"] = Field(
        default="latest_wins",
        description="Phase 12: 多个 Replanner patch 冲突时的解决策略",
    )

    # ── Phase 13: Tiered Blackboard ─────────────────────────────
    enable_tiered_blackboard: bool = Field(
        default=True,
        description="Phase 13: 启用分层 Blackboard（默认 True, 保持 v1 扁平模式兼容）",
    )
    blackboard_tier1_max_waves: int = Field(
        default=4, ge=1, le=20,
        description="Phase 13: Tier 1 wave_private 最多保留的 wave 数（超过自动 merge）",
    )
    blackboard_delta_export_enabled: bool = Field(
        default=True,
        description="Phase 13: export_for_isolated_node 支持 Delta 模式",
    )
    blackboard_priority_propagation_enabled: bool = Field(
        default=True,
        description="Phase 13: 高价值节点输出自动提升到 Tier 3",
    )

    # ── Phase 14: Federation Circuit v2 ─────────────────────────
    federation_circuit_v2_enabled: bool = Field(
        default=True,
        description="Phase 14: 启用 Agent 粒度熔断 + 状态快照 + 自动恢复（默认 True, 保持 v1 兼容）",
    )
    federation_circuit_probe_interval_seconds: int = Field(
        default=30, ge=5, le=300,
        description="Phase 14: HALF_OPEN 状态下自动探测间隔（秒）",
    )
    federation_circuit_probe_timeout_ms: int = Field(
        default=1000, ge=200, le=10000,
        description="Phase 14: 单次健康探测超时（ms）",
    )
    federation_snapshot_on_circuit_open: bool = Field(
        default=True,
        description="Phase 14: 熔断时是否抓取远端执行快照",
    )

    # ── Phase 15: Dynamic ExecutionMode ────────────────────────
    enable_dynamic_execution_mode: bool = Field(
        default=True,
        description="Phase 15: 启用运行时 ExecutionMode 自适应（默认 True）",
    )
    enable_dynamic_mode_llm: bool = Field(
        default=True,
        description="Phase 15: ExecutionMode 动态切换时启用 LLM 辅助判断（默认 True）",
    )
    dynamic_mode_confidence_threshold: float = Field(
        default=0.7, ge=0.5, le=0.99,
        description="Phase 15: 模式切换决策置信度阈值",
    )
    dynamic_mode_per_node_limit: int = Field(
        default=3, ge=1, le=10,
        description="Phase 15: 单个节点最多允许模式切换次数（防止抖动）",
    )

    # ── Phase 16: Causal Graph ──────────────────────────────────
    enable_causal_graph: bool = Field(
        default=True,
        description="Phase 16: 启用 CausalGraph 实体 + LangGraph 循环边支持（默认 True, 保持 DagPlan 兼容）",
    )
    causal_graph_max_loops_per_edge: int = Field(
        default=2, ge=1, le=5,
        description="Phase 16: 单条 CONDITIONAL_LOOP 边最多循环次数",
    )
    causal_graph_llm_generation_enabled: bool = Field(
        default=True,
        description="Phase 16: LLM Native Planner v2 是否自动生成 causal_edges",
    )

    # ── Phase 17: Durable Execution ────────────────────────────
    enable_delta_checkpoint: bool = Field(
        default=True,
        description="Phase 17: 启用 DeltaCheckpointStore 增量 Checkpoint (Temporal 风格, 默认 True)",
    )
    checkpoint_mode: Literal["standard", "delta"] = Field(
        default="delta",
        description="Checkpoint 存储模式: standard 全量 / delta 增量 (Temporal 风格)",
    )
    delta_checkpoint_atomic_transfer: bool = Field(
        default=True,
        description="Phase 17: PlanPatch + Blackboard + Checkpoint 三者原子保存",
    )
    run_cancel_safe_at_wave_boundary: bool = Field(
        default=True,
        description="Phase 17: Run 取消时等待 Wave 边界安全退出（而非硬杀）",
    )

    # ── Phase 18: Self-Reflection Loop ──────────────────────────
    enable_reflection_loop: bool = Field(
        default=True,
        description="Phase 18: 启用反思循环（默认 True）. 由主路径 self_reflection 循环驱动, 不再依赖已删除的 enable_supervisor_loop",
    )
    reflection_trigger_threshold: float = Field(
        default=0.5, ge=0.0, le=1.0,
        description="Phase 18: Reflection 触发阈值 —— MetaCognition score 低于此值触发 LLM 语义反思",
    )
    reflection_inject_to_adapt: bool = Field(
        default=True,
        description="Phase 18: 将反思信号注入 ADAPT 分支 (整体重新规划)",
    )
    reflection_inject_to_replan: bool = Field(
        default=True,
        description="Phase 18: 将反思信号注入 REPLAN 分支 (局部重规划)",
    )
    reflection_confidence_for_override: float = Field(
        default=0.7, ge=0.5, le=0.99,
        description="Phase 18: LLM 反思置信度 >= 此值时可覆盖 Supervisor 原始决策",
    )

    # ── Phase 19: Plan Compiler ──────────────────────────────────
    enable_plan_compiler: bool = Field(
        default=True,
        description="Phase 19: 启用 DagPlan 编译中间层 (四校验 + 三优化, 默认 True)",
    )
    plan_compiler_strict_mode: bool = Field(
        default=True,
        description="Phase 19: strict_mode=True 时校验失败直接 raise PlanCompilationError",
    )
    plan_compiler_optimization_enabled: bool = Field(
        default=True,
        description="Phase 19: PlanCompiler 是否启用 WaveBalancer / CostEstimator / LatencyEstimator",
    )
    plan_compiler_wave_balance_target: float = Field(
        default=0.8, ge=0.3, le=0.99,
        description="Phase 19: WaveBalancer 目标平衡比 (0.8 = wave 内节点数方差 <= 20%)",
    )

    # ── Phase 20: Agent Manifest V2 ──────────────────────────────
    agent_manifest_v2_enabled: bool = Field(
        default=True,
        description="Phase 20: 启用 AgentManifest V2 结构化契约 (CapabilitySpec + PricingTier, 默认 True)",
    )
    agent_manifest_v2_fallback_to_v1: bool = Field(
        default=True,
        description="Phase 20: V2 未声明时自动从 V1 capabilities 字段 fallback",
    )
    agent_manifest_v2_capability_enforcement: bool = Field(
        default=True,
        description="Phase 20: Replanner 是否强制要求 CapabilitySpec 精确匹配 (否则 fallback 语义相似度)",
    )

    # ── Phase 21: Capability-Aware Replanner + Direct Handoff ──
    enable_capability_aware_replanner: bool = Field(
        default=True,
        description="Phase 21: Replanner S2 追加结构化能力匹配 + 历史成功率加权 (默认 True)",
    )
    direct_handoff_enabled: bool = Field(
        default=True,
        description="Phase 21: 启用 Agent 运行时绕过 Planner 直接路由 (默认 True)",
    )
    direct_handoff_max_depth: int = Field(
        default=2, ge=1, le=5,
        description="Phase 21: Direct Handoff 最大链式传递深度",
    )

    # ── Phase 22: Plan Tree ──────────────────────────────────────
    enable_plan_tree: bool = Field(
        default=True,
        description="Phase 22: 启用 PlanTree 递归子计划嵌套 (统一父子 Plan 执行/持久化/回放, 默认 True)",
    )
    plan_tree_max_depth: int = Field(
        default=3, ge=1, le=6,
        description="Phase 22: PlanTree 最大嵌套深度 (防递归失控)",
    )
    plan_tree_delta_unified_checkpoint: bool = Field(
        default=True,
        description="Phase 22: 是否统一父子 Plan 的 DeltaCheckpoint (Phase 17 深化)",
    )
    plan_tree_memory_unified_collection: bool = Field(
        default=True,
        description="Phase 22: 是否统一父子 Plan 的 PlanMemory 经验收集 (Phase 5 深化)",
    )

    # ── Phase 23: 生产级加固 ─────────────────────────────────────
    enable_cost_budget_allocator: bool = Field(
        default=True,
        description="Phase 23: 启用 Wave 级动态预算分配 (默认 True, TokenGovernor 总量硬限制保留)",
    )
    cost_budget_per_wave_ratio: float = Field(
        default=0.25, ge=0.05, le=0.5,
        description="Phase 23: 单 Wave 预算占总预算的比例上限",
    )
    chaos_runner_enabled_in_ci: bool = Field(
        default=False,
        description="Phase 23: CI/CD 是否自动运行 DagChaosRunner 测试",
    )
    plan_regression_test_enabled: bool = Field(
        default=True,
        description="Phase 23: 生产部署前是否自动运行 PlanRegressionTest",
    )
    plan_regression_similarity_threshold: float = Field(
        default=0.7, ge=0.5, le=0.95,
        description="Phase 23: 最终 output 语义相似度低于此阈值时标记为回退",
    )

    # ── Phase 24: 可观测性 + 协议对齐 ────────────────────────────
    enable_plan_diff_api: bool = Field(
        default=True,
        description="Phase 24: 暴露 PlanDiff API (PlanRegressionTest 结果查询)",
    )
    enable_timeline_api: bool = Field(
        default=True,
        description="Phase 24: 暴露 Timeline API (Wave 时间线 / Supervisor 决策时间线)",
    )
    enable_live_blackboard_inspector: bool = Field(
        default=True,
        description="Phase 24: 暴露 TieredBlackboard 实时 Inspector API",
    )
    enable_plan_benchmark_harness: bool = Field(
        default=False,
        description="Phase 24: 启用 PlanBenchmarkHarness (A/B Planner 对比基准, 仅研发用)",
    )
    a2a_protocol_enabled: bool = Field(
        default=True,
        description="Phase 24: 启用 A2A 标准协议消息输出 (Agent Task Artifact)",
    )
    mcp_auto_register_internal_agents: bool = Field(
        default=True,
        description="Phase 24: 将内部 Agent 自动暴露为 MCP Server Tool (默认 True)",
    )
    agui_serialization_enabled: bool = Field(
        default=True,
        description="Phase 24: 启用 AG-UI 任务序列化 (LangGraph Studio 互操作)",
    )

    # ── Phase 25: LangGraph Pregel 原生执行融合 ────────────────────
    enable_pregel_execution: bool = Field(
        default=True,
        description="Phase 25: 启用 LangGraph Pregel 原生 Wave 执行 (替代 DagExecutorV2 Wave 并行)",
    )
    pregel_subgraph_merge_enabled: bool = Field(
        default=True,
        description="Phase 25: PlanTree 子计划自动编译为 LangGraph Subgraph 并合并",
    )
    pregel_checkpoint_mode: Literal["langgraph_native", "delta_v2", "off"] = Field(
        default="delta_v2",
        description="Phase 25: Pregel checkpoint 存储模式",
    )
    pregel_streaming_mode: Literal["off", "node", "token"] = Field(
        default="node",
        description="Phase 25: Pregel streaming 粒度 (off/node/token)",
    )
    pregel_max_parallel_waves: int = Field(
        default=4,
        ge=1,
        le=16,
        description="Phase 25: Pregel 运行时最大并行 Wave 数 (覆盖 dag_wave_concurrency)",
    )

    # ── Phase 26: Linux Foundation A2A 1.0 标准深度对齐 ────────────
    enable_a2a_task_api: bool = Field(
        default=True,
        description="Phase 26: 暴露 A2A Task API V1 /tasks 端点 (GET/POST/CANCEL/RESUBMIT)",
    )
    enable_federation_plan_dispatcher_v2: bool = Field(
        default=True,
        description="Phase 26: FederationPlanDispatcher V2 (A2A 协议驱动的跨引擎 Plan 分发)",
    )
    federation_plan_dispatcher_delegation: bool = Field(
        default=True,
        description="Phase 26: FederationPlanDispatcher V2 委托模式 (auto_delegate 策略)",
    )
    a2a_task_push_notifications: bool = Field(
        default=True,
        description="Phase 26: A2A Task Push Notifications (WS / SSE / Webhook)",
    )
    a2a_multimodal_artifact_enabled: bool = Field(
        default=True,
        description="Phase 26: A2A Multimodal Artifact (binary content + mime_type)",
    )

    # ── Phase 27: Reflection Database 三层存储 ──────────────────────
    enable_reflection_database: bool = Field(
        default=False,
        description="Phase 27: 启用 RunExperienceStore / WaveExecutionStore / PlanMemory 三层存储",
    )
    reflection_run_experience_enabled: bool = Field(
        default=False,
        description="Phase 27: RunExperienceStore (完整 Run 经验 + 上下文 + 结果)",
    )
    reflection_wave_execution_enabled: bool = Field(
        default=False,
        description="Phase 27: WaveExecutionStore (Wave 级别粒度 + 元认知信号)",
    )
    reflection_plan_memory_enabled: bool = Field(
        default=False,
        description="Phase 27: PlanMemory (成功 Plan 模板库 + pattern 索引)",
    )
    reflection_vector_backend: Literal["pgvector", "faiss", "off"] = Field(
        default="pgvector",
        description="Phase 27: PlanMemory 向量检索后端 (默认 pgvector)",
    )

    # ── Phase 28: OTel 全链路追踪 ──────────────────────────────────
    enable_otel_full_chain_trace: bool = Field(
        default=False,
        description="Phase 28: 启用 OTel 全链路 Node Span 埋点 (以 run_id 为 trace_id, 供评测 trace 取数按 run 聚合)",
    )

    # ── Phase 29: Cognitive Reflection + Plan Mutation ──────────────
    enable_cognitive_reflection: bool = Field(
        default=False,
        description="Phase 29: 启用认知反思层 (CognitiveReflectionLoop → DagPlanPatch 直接产出)",
    )
    cognitive_reflection_interval_iterations: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Phase 29: CognitiveReflection 每 N 轮 Supervisor 迭代触发一次",
    )
    cognitive_plan_mutation_enabled: bool = Field(
        default=False,
        description="Phase 29: 允许 CognitiveReflection 产出的 DagPlanPatch 直接修改 DagPlan",
    )
    cognitive_mutation_conflict_strategy: Literal["fail", "latest_wins", "merge", "conservative"] = Field(
        default="latest_wins",
        description="Phase 29: Plan Mutation 冲突处理策略",
    )

    # ── Phase 30: DagPlanPatch 全链路统一 ──────────────────────────
    enable_patch_applicator_v2: bool = Field(
        default=False,
        description="Phase 30: DagPlanPatchApplicator V2 (原子操作 + 冲突检测 + 版本号)",
    )
    patch_applicator_version_conflict_check: bool = Field(
        default=True,
        description="Phase 30: DagPlanPatchApplicator 应用前先校验 Plan 版本号",
    )
    patch_applicator_atomic_apply: bool = Field(
        default=True,
        description="Phase 30: DagPlanPatchApplicator 全 Patch 原子应用 (任一修改失败则全部回滚)",
    )
    patch_applicator_audit_log: bool = Field(
        default=True,
        description="Phase 30: DagPlanPatchApplicator 每次应用写入审计日志",
    )

    # ── Phase 31: 前端 V3 可视化控制台 ──────────────────────────────
    frontend_v3_enabled: bool = Field(
        default=False,
        description="Phase 31: 启用前端 V3 API 端点 (G6/D3 驱动 DagCanvas / SupervisorTimeline / PlanDiff)",
    )
    frontend_v3_dag_canvas_enabled: bool = Field(
        default=False,
        description="Phase 31: DagCanvas (DAG 拓扑可视化 + 实时节点状态)",
    )
    frontend_v3_supervisor_timeline_enabled: bool = Field(
        default=False,
        description="Phase 31: SupervisorTimeline (决策时间线 + LLM thinking)",
    )
    frontend_v3_plan_diff_enabled: bool = Field(
        default=False,
        description="Phase 31: PlanDiff (Plan 版本对比 + Patch 可视化)",
    )
    frontend_v3_wave_gantt_enabled: bool = Field(
        default=False,
        description="Phase 31: WaveGantt (Wave 执行甘特图 + 关键路径高亮)",
    )

    # ── Phase 32: 生产级集成 + 性能回归 ──────────────────────────────
    enable_settings_priority_matrix: bool = Field(
        default=False,
        description="Phase 32: 启用 SettingsPriorityMatrix (CLI > 环境变量 > pyproject.toml > default)",
    )
    enable_e2e_integration_test: bool = Field(
        default=False,
        description="Phase 32: 启用端到端集成测试 (CI 运行完整 Supervisor Loop)",
    )
    enable_performance_regression_guard: bool = Field(
        default=False,
        description="Phase 32: 启用性能回归守卫 (P95 latency / cost 超阈值 fail CI)",
    )

    checkpointer_pool_max_size: int = Field(
        default=8, ge=2, le=32,
        description="AsyncPostgresSaver 连接池最大连接数",
    )

    redis_config_cache_ttl: int = Field(
        default=30, ge=5, le=300,
        description="Redis 配置热缓存 TTL (秒)",
    )
    circuit_breaker_enabled: bool = Field(
        default=True,
        description="Agent 粒度熔断机制开关",
    )


    # ── Phase 18-32 别名属性 (统一 camelCase 命名风格) ──────────
    @property
    def enable_manifest_v2_validation(self) -> bool:
        return self.agent_manifest_v2_enabled

    @property
    def enable_direct_handoff(self) -> bool:
        return self.direct_handoff_enabled

    @property
    def enable_dag_chaos(self) -> bool:
        return self.chaos_runner_enabled_in_ci

    @property
    def enable_plan_regression_test(self) -> bool:
        return self.plan_regression_test_enabled

    @property
    def enable_protocol_aligner(self) -> bool:
        return self.a2a_protocol_enabled

    @property
    def enable_benchmark_harness(self) -> bool:
        return self.enable_plan_benchmark_harness

    @property
    def cost_budget_total_tokens(self) -> int:
        return 50000

    # ── Object Storage ────────────────────────────────────────────────
    object_store_backend: Literal["local", "minio", "s3"] = Field(default="local")
    object_store_endpoint: str = Field(default="localhost:9000")
    object_store_access_key: str | None = Field(default=None)
    object_store_secret_key: SecretStr | None = Field(default=None, description='Secret — auto-masked in repr()')
    object_store_bucket: str = Field(default="agentportcore-knowledge")
    object_store_use_ssl: bool = Field(default=False)
    object_store_local_dir: str = Field(default="./.agentportcore/object-store")
    object_store_tenant_prefix_enabled: bool = Field(
        default=True,
        description="7.6.3 对象存储 (MinIO/S3) key 自动加租户前缀 tenant/{tid}/ 实现租户隔离; 无租户上下文时不加, 兼容后台任务",
    )
    object_store_sse_enabled: bool = Field(
        default=False,
        description="7.6.3 对象存储服务端加密 (SSE-S3/SSE-KMS): 开启后 put_object 传递 SSE 上下文; 需 MinIO/S3 服务端已配置 KMS 或默认加密, 否则忽略",
    )
    object_store_sse_kms_key_id: str | None = Field(
        default=None,
        description="7.6.3 SSE-KMS 主密钥 ID (云 KMS 或 MinIO KES); 配置后 put_object 使用 SseKMS; 留空则 SSE 依赖服务端 bucket 默认加密策略",
    )

    # ── Cache ─────────────────────────────────────────────────────────
    knowledge_cache_enabled: bool = Field(default=False)
    knowledge_search_cache_ttl: int = Field(default=300)
    knowledge_meta_cache_ttl: int = Field(default=600)
    knowledge_stats_cache_ttl: int = Field(default=120)

    # ── Knowledge Base ────────────────────────────────────────────────
    knowledge_default_embedding_model: str = Field(default="text-embedding-v3")
    knowledge_default_embedding_dim: int = Field(default=1024)
    knowledge_default_chunk_size: int = Field(default=512)
    knowledge_default_chunk_overlap: int = Field(default=64)
    knowledge_default_strategy: Literal["vector", "bm25", "hybrid", "hybrid_rerank"] = Field(default="hybrid_rerank")
    knowledge_default_reranker_enabled: bool = Field(default=False)
    knowledge_default_reranker_model: str = Field(default="bge-reranker-v2-m3")
    knowledge_bm25_weight: float = Field(default=0.4)
    knowledge_vector_weight: float = Field(default=0.6)
    knowledge_graph_weight: float = Field(default=0.15)
    knowledge_trgm_weight: float = Field(default=0.15)
    knowledge_rrf_k: int = Field(default=60)
    knowledge_adaptive_weights: bool = Field(default=True)
    knowledge_multimodal_auto_enrich: bool = Field(default=True)
    knowledge_multimodal_enrich_to_chunks: bool = Field(default=True)
    knowledge_query_router_backend: Literal["regex", "bert"] = Field(default="regex")
    knowledge_dense_recall_top_k: int = Field(default=100)
    knowledge_sparse_recall_top_k: int = Field(default=50)
    knowledge_rerank_top_k: int = Field(default=30)
    knowledge_rerank_adaptive_enabled: bool = Field(default=False, description="Scale rerank candidates with total recall size")
    knowledge_rerank_adaptive_min: int = Field(default=10)
    knowledge_rerank_adaptive_max: int = Field(default=60)
    knowledge_default_parser: str = Field(default="auto")
    knowledge_default_chunker: Literal["recursive", "semantic", "separator", "parent_child"] = Field(
        default="recursive"
    )

    knowledge_max_chunks_per_kb: int = Field(default=100_000)
    knowledge_max_files_per_kb: int = Field(default=1_000)
    knowledge_max_kbs_per_user: int = Field(default=50)
    knowledge_max_file_size: int = Field(default=200 * 1024 * 1024, description="max single uploaded file size for knowledge ingest (supports audio/video)")
    knowledge_allowed_extensions: list[str] = Field(
    default_factory=lambda: [
        "pdf", "docx", "doc", "md", "markdown", "txt", "html", "htm",
        "csv", "json", "jsonl", "xlsx", "xls", "pptx", "ppt", "epub",
        "png", "jpg", "jpeg", "webp", "gif", "bmp", "tiff", "tif", "heic",
        "mp3", "wav", "ogg", "flac", "m4a", "aac", "opus", "webm",
        "mp4", "mov", "avi", "mkv", "m4v",
    ]
)

    knowledge_ingest_concurrency: int = Field(default=4)
    knowledge_ingest_max_retry: int = Field(default=3)
    knowledge_ingest_lock_timeout_seconds: int = Field(default=300)
    knowledge_retriever_timeout_ms: int = Field(default=3000)

    knowledge_janitor_interval_seconds: int = Field(default=3600)
    knowledge_soft_delete_grace_days: int = Field(default=7)

    knowledge_governance_enabled: bool = Field(default=True)
    knowledge_governance_interval_seconds: int = Field(default=7200)
    knowledge_auto_dedup_enabled: bool = Field(default=True)
    knowledge_auto_dedup_threshold: float = Field(default=0.95)
    knowledge_auto_freshness_enabled: bool = Field(default=True)
    knowledge_stale_chunk_days: int = Field(default=180)

    knowledge_vector_backend: Literal["pgvector", "qdrant", "milvus"] = Field(default="pgvector")
    knowledge_vector_fallback_chain: list[str] = Field(default_factory=lambda: ["pgvector", "qdrant", "milvus"])
    knowledge_qdrant_url: str = Field(default="http://localhost:6333")
    knowledge_qdrant_api_key: str | None = Field(default=None)
    knowledge_milvus_host: str = Field(default="localhost")
    knowledge_milvus_port: int = Field(default=19530)
    knowledge_milvus_user: str = Field(default="root")
    knowledge_milvus_password: SecretStr | None = Field(default=None, description='Secret — auto-masked in repr()')
    knowledge_milvus_db: str = Field(default="default")

    knowledge_ingest_use_redis_lock: bool = Field(default=False)

    auto_knowledge_graph_build: bool = Field(default=True)
    graph_extractor_model: str | None = Field(default=None, description="LLM model for knowledge graph extraction; defaults to default_llm_model")
    knowledge_graph_backend: Literal["postgres", "neo4j"] = Field(default="postgres")
    knowledge_neo4j_uri: str = Field(default="bolt://localhost:7687")
    knowledge_neo4j_user: str = Field(default="neo4j")
    knowledge_neo4j_password: SecretStr | None = Field(default=None, description='Secret — auto-masked in repr()')
    knowledge_neo4j_database: str = Field(default="neo4j")

    knowledge_default_language: Literal["english", "chinese", "auto"] = Field(default="english")

    knowledge_reranker_backend: Literal["bge_local", "cohere", "none"] = Field(default="none")
    knowledge_reranker_fallback_chain: list[str] = Field(default_factory=lambda: ["bge_local", "cohere", "none"])
    knowledge_sparse_retriever_enabled: bool = Field(default=True)
    knowledge_trgm_retriever_enabled: bool = Field(default=True)
    knowledge_graph_retriever_enabled: bool = Field(default=False)

    knowledge_query_expansion_enabled: bool = Field(default=False, description="Enable query rewriting / HyDE / sub-question decomposition via LLM before retrieval")
    knowledge_query_expansion_model: str | None = Field(default=None, description="LLM model override for query expansion; defaults to default_llm_model")
    knowledge_query_expansion_num_rewrites: int = Field(default=3)
    knowledge_query_expansion_num_subquestions: int = Field(default=2)
    knowledge_query_expansion_cache_enabled: bool = Field(default=False, description="Cache HyDE/query-expansion results per normalized query")
    knowledge_query_expansion_cache_ttl: int = Field(default=3600, description="HyDE/expansion cache TTL in seconds")
    knowledge_hyde_enabled: bool = Field(default=False, description="Enable Hypothetical Document Embeddings for vector retrieval")

    knowledge_sentence_window_enabled: bool = Field(default=False, description="Expand retrieved chunks with neighboring sentences (Sentence-Window Retrieval)")
    knowledge_sentence_window_before: int = Field(default=3)
    knowledge_sentence_window_after: int = Field(default=3)
    knowledge_auto_merge_enabled: bool = Field(default=False, description="Auto-merge similar chunks from the same file/group after retrieval")
    knowledge_auto_merge_group_by: str = Field(default="file_id")
    knowledge_auto_merge_max_groups: int = Field(default=5)

    knowledge_pdf_deep_parse: bool = Field(default=False, description="Enable deep PDF parsing: heading detection, table extraction, image captioning")
    knowledge_crag_enabled: bool = Field(default=False, description="Conversational RAG: use chat history to enhance retrieval")
    knowledge_crag_max_history_turns: int = Field(default=5)
    knowledge_crag_history_summary_enabled: bool = Field(default=False)

    knowledge_context_compaction_enabled: bool = Field(
        default=False, description="Deduplicate + compact retrieval results into context windows"
    )
    knowledge_context_compaction_dedup_threshold: float = Field(default=0.85)
    knowledge_context_compaction_max_sentences: int = Field(default=3)
    knowledge_context_compaction_max_chars: int = Field(default=400)

    embeddings_backend: Literal["openai", "ollama", "dashscope"] = Field(default="dashscope")
    embeddings_fallback_chain: list[str] = Field(default_factory=lambda: ["dashscope", "openai", "ollama"])

    knowledge_circuit_breaker_enabled: bool = Field(default=True)
    knowledge_cb_failure_threshold: int = Field(default=5)
    knowledge_cb_recovery_seconds: int = Field(default=30)
    knowledge_cb_redis_sync: bool = Field(default=False)

    internal_service_uids: list[str] = Field(
        default_factory=list,
        description="7.7.3/7.7.7 内部服务账号 uid 白名单; 命中后仅在 internal_service_allowed_capabilities 范围内绕过 ReBAC 并写审计, 普通用户 uid 不得绕过",
    )
    internal_service_allowed_capabilities: list[str] = Field(
        default_factory=lambda: ["read"],
        description="7.7.7 内部服务账号绕过允许的 capability scope; 默认仅 read, 写/管理须真实授权",
    )
    knowledge_search_cache_ttl: int = Field(default=300)

    graph_extractor_max_concurrency: int = Field(default=2)
    graph_extractor_timeout_seconds: int = Field(default=60)
    graph_extractor_max_retry: int = Field(default=3)

    knowledge_reindex_batch_size: int = Field(default=50)
    knowledge_reindex_concurrency: int = Field(default=1)

    kb_temporal_rerank_enabled: bool = Field(default=False)
    kb_authority_rerank_enabled: bool = Field(default=False)
    kb_authority_weight: float = Field(default=0.3)

    knowledge_eval_enabled: bool = Field(default=False)

    knowledge_chunker_extensions: list[str | dict[str, Any]] = Field(default_factory=list)
    knowledge_parser_extensions: list[str | dict[str, Any]] = Field(default_factory=list)

    knowledge_url_whitelist: list[str] = Field(default_factory=list)
    knowledge_url_max_download_bytes: int = Field(default=20 * 1024 * 1024)
    knowledge_url_fetch_timeout_seconds: float = Field(default=30.0)
    knowledge_url_max_redirects: int = Field(default=5)
    knowledge_webhook_secret: SecretStr | None = Field(default=None, description="Webhook HMAC secret for push ingestion")

    # ── Multimodal ──────────────────────────────────────────────────
    multimodal_minio_url: str = Field(default="http://localhost:9000", description="MinIO object storage endpoint")
    multimodal_minio_access_key: str | None = Field(default=None)
    multimodal_minio_secret_key: SecretStr | None = Field(default=None)
    multimodal_minio_bucket: str = Field(default="agentportcore-multimodal")
    multimodal_minio_public_base: str | None = Field(default=None, description="Public URL base for uploaded objects (e.g. CDN / proxy)")
    multimodal_object_proxy_base: str = Field(
        default="/api/engine",
        description="前端访问多模态对象的引擎代理前缀 (vite dev / nginx 均为 /api/engine); 配置了 multimodal_minio_public_base 时优先走 CDN",
    )
    multimodal_minio_upload_dir: str = Field(default="uploads", description="directory / prefix inside the bucket")

    multimodal_ocr_mineru_url: str | None = Field(default=None, description="MinerU / MagicPDF HTTP API endpoint for OCR fallback")
    multimodal_ocr_mineru_api_key: str | None = Field(default=None)
    multimodal_ocr_paddlex_url: str | None = Field(default=None, description="PaddleX HTTP API endpoint for OCR fallback")
    multimodal_ocr_paddlex_lang: str = Field(default="ch", description="PaddleOCR language: ch / en / jp / korean / french ...")

    multimodal_asr_funasr_url: str | None = Field(default=None, description="FunASR HTTP API endpoint for ASR fallback")
    multimodal_asr_funasr_api_key: str | None = Field(default=None)
    multimodal_asr_funasr_hotwords: str | None = Field(default=None, description="FunASR hotwords, comma-separated or JSON string")
    multimodal_asr_funasr_language: str = Field(default="auto", description="FunASR language: auto / zh / en / yue / wu ...")
    multimodal_asr_faster_whisper_model: str = Field(default="small", description="Faster-Whisper model size when running locally: tiny / base / small / medium / large-v3")
    multimodal_asr_faster_whisper_device: str = Field(default="auto", description="auto / cpu / cuda / mps")
    multimodal_asr_faster_whisper_language: str | None = Field(default=None, description="Force language for faster-whisper: zh / en / None for auto-detect")

    multimodal_image_compress_enabled: bool = Field(default=True)
    multimodal_image_max_pixels: int = Field(default=2048 * 2048)
    multimodal_image_quality: int = Field(default=85)

    # ── Agent Features ────────────────────────────────────────────────
    dynamic_agent_registration: bool = Field(default=True)
    agent_market_enabled: bool = Field(default=True)
    agent_market_flush_interval_seconds: int = Field(default=300)
    adaptive_dag_enabled: bool = Field(default=False)
    skill_market_enabled: bool = Field(default=True)
    store_enabled: bool = Field(default=True)

    # ── Checkpoint ────────────────────────────────────────────────────
    checkpoint_enabled: bool = Field(default=True)
    checkpoint_store: Literal["postgres", "memory"] = Field(default="postgres")
    # checkpoint_mode 已在 Phase 17 Durable Execution section 定义 (L360)
    checkpoint_ttl_days: int = Field(default=7, ge=1, description="Checkpoint 过期 TTL（天），超过此时间自动清理")
    checkpoint_keep_per_thread: int = Field(default=50, ge=5, description="每个 thread 保留的 checkpoint 版本上限")
    checkpoint_janitor_interval_minutes: int = Field(default=30, ge=5, description="定时清理任务间隔（分钟）")
    # ── DAG Persistence / Recovery ────────────────────────────────────
    dag_persistence_enabled: bool = Field(default=True)
    dag_recovery_on_startup: bool = Field(default=True)
    llm_replan_max_nodes: int = Field(default=20)

    # ── Event Bus ─────────────────────────────────────────────────────
    event_bus_backend: Literal["memory", "pg_persist"] = Field(default="memory")
    memory_event_history_max: int = Field(
        default=5000, ge=100, description="MemoryEventBus 历史事件上限（超过自动截断），PgPersistentEventBus 忽略此值"
    )

    # ── Security: Verification ────────────────────────────────────────
    verifier_enabled: bool = Field(default=True)
    verifier_mode: Literal["auto", "llm_judge", "sandbox_exec"] = Field(default="auto")
    verifier_complexity_threshold: str = Field(default="L3")
    verifier_max_sandbox_timeout_seconds: int = Field(default=60)

    # ── Security: Tool ────────────────────────────────────────────────
    tool_security_enabled: bool = Field(default=True)
    tool_param_validation: bool = Field(default=True)
    tool_sideeffect_detection: bool = Field(default=True)

    # ── Authorization Service (authz-service, 实施方案阶段二) ───────────
    # 适配器装配: postgres(迁移过渡/回退) | authz_service(独立服务, SpiceDB+OPA) | memory(零依赖)
    permission_adapter_impl: Literal["postgres", "authz_service", "memory"] = Field(default="postgres")
    authz_service_base_url: str = Field(default="http://localhost:5052")
    authz_service_token: str = Field(default="", description="服务账号访问 authz-service 的 Bearer token")
    authz_service_timeout_seconds: float = Field(default=3.0)
    # 影子验证: 开启后 PG 与 authz-service 双写、读对比, 不一致仅告警不切流 (7.16.3)
    authz_service_shadow_enabled: bool = Field(default=False)
    # ABAC 模式: off(不评估) | log_only(仅记录不拦截) | enforce(拒绝) (7.16.4)
    authz_service_abac_mode: Literal["off", "log_only", "enforce"] = Field(default="off")
    # 本地缓存 (SDK 侧)
    authz_cache_enabled: bool = Field(default=True)
    authz_cache_ttl_seconds: int = Field(default=60)
    authz_cache_max_size: int = Field(default=10000)
    authz_cache_bypass_actions: list[str] = Field(
        default_factory=lambda: ["delete", "share", "manage"],
        description="高安全动作绕过本地缓存直查 authz-service (7.17.3), 避免缓存窗口内越权",
    )
    # authz-service 启动时执行 PG -> SpiceDB 全量回填 (7.16.2 / 13.3.2), 幂等可重入; 失败仅告警不阻塞启动
    authz_service_startup_full_sync: bool = Field(default=True)
    # 权限变更后 token 实时吊销 (Redis 黑名单 jti + 按 uid 吊销时间戳, 7.8.9)
    authz_token_revocation_enabled: bool = Field(
        default=True,
        description="权限变更时吊销该 uid 已签发 token (Redis 不可用时优雅降级, 残留风险受 TTL 约束)",
    )
    # 异常行为 → 风险画像 → ABAC 收紧闭环 (7.4.7, 不依赖外部风控系统, 基于审计/metrics 内闭环)
    authz_risk_detection_enabled: bool = Field(
        default=True,
        description="检测异常行为并更新主体 risk_level, 驱动 ABAC 自动收紧 (Redis/PG 故障时降级放行)",
    )
    authz_risk_window_seconds: int = Field(default=60, description="异常行为滑动窗口(秒)")
    authz_risk_elevated_threshold: int = Field(default=5, description="窗口内授权失败次数达到 elevated")
    authz_risk_high_threshold: int = Field(default=15, description="窗口内授权失败次数达到 high")
    authz_risk_cross_tenant_probes: int = Field(default=3, description="窗口内跨租户探测租户数达到 high")
    authz_risk_decay_minutes: int = Field(default=30, description="观察期(无异常)后 risk_level 自动回落一级")
    # authz-service 进程内部依赖 (SpiceDB HTTP 网关 + OPA)
    spicedb_http_url: str = Field(default="http://localhost:8443")
    spicedb_token: str = Field(default="", description="SpiceDB preshared key")
    opa_url: str = Field(default="http://localhost:8181")
    opa_policy_path: str = Field(default="agentportcore/authz")

    # ── Governance / HITL ─────────────────────────────────────────────
    governance_enabled: bool = Field(default=True)
    hitl_enabled: bool = Field(default=True)
    default_risk_level: Literal["L0_AUTO", "L1_THRESHOLD", "L2_APPROVAL", "L3_REVIEW"] = Field(default="L1_THRESHOLD")
    approval_poll_interval_seconds: float = Field(default=2.0)
    approval_timeout_seconds: int = Field(default=1800)

    # ── Webhook ────────────────────────────────────────────────────────
    webhook_enabled: bool = Field(default=True)
    webhook_max_retries: int = Field(default=3)
    webhook_rate_limit_per_min: int = Field(default=100)

    # ── Memory ─────────────────────────────────────────────────────────
    memory_auto_orchestration: bool = Field(default=True)
    memory_pre_run_boost: bool = Field(default=True)
    memory_post_run_consolidation: bool = Field(default=True)
    memory_poisoning_guard: bool = Field(default=True)
    memory_pg_persist: bool = Field(
        default=True,
        description="Persist semantic/procedural memory entries to Postgres for durability across restarts",
    )
    memory_pg_seed_on_startup: bool = Field(
        default=True,
        description="Load persisted memory entries from Postgres into the in-memory store at boot",
    )
    memory_pg_embedding_dim: int = Field(
        default=1024, description="Vector dimension for pgvector column on memory tables, 与全链 1024 维统一"
    )

    # ── Cognitive Memory (实施文档 v34) ────────────────────────────────
    cognitive_memory_enabled: bool = Field(default=True, description="是否启用认知记忆架构（分层记忆 + 混合检索）")
    core_memory_max_tokens: int = Field(default=1500, description="Core Memory 最大 token 数")
    memory_window_summary_threshold: int = Field(
        default=20, description="消息超过该阈值触发滚动摘要"
    )
    memory_retrieval_vector_top_k: int = Field(default=20, description="向量检索粗召回 Top-K")
    memory_retrieval_text_top_k: int = Field(default=20, description="全文检索召回 Top-K")
    memory_retrieval_final_top_k: int = Field(default=5, description="最终返回 Top-K")
    memory_retrieval_rrf_k: int = Field(default=60, description="RRF 融合常数 k")
    memory_retrieval_similarity_threshold: float = Field(
        default=0.5, description="向量相似度过滤阈值"
    )
    memory_rerank_enabled: bool = Field(
        default=True, description="是否启用 LLM Rerank 精排"
    )
    memory_rerank_candidate_k: int = Field(
        default=20, description="Rerank 候选数"
    )
    memory_crag_enabled: bool = Field(
        default=True, description="CRAG 置信度评估与查询改写"
    )
    memory_crag_low_confidence_threshold: float = Field(
        default=0.5, description="CRAG 低置信度阈值，低于则触发查询改写"
    )
    memory_crag_max_rewrites: int = Field(
        default=1, description="CRAG 最大查询改写次数"
    )
    memory_dedup_threshold: float = Field(
        default=0.92, description="记忆去重相似度阈值"
    )
    memory_decay_half_life_days: float = Field(
        default=30.0, description="记忆质量衰减半衰期（天）"
    )
    memory_quality_archive_threshold: float = Field(
        default=0.2, description="质量分低于该阈值自动归档"
    )
    memory_consolidation_enabled: bool = Field(
        default=True, description="Run 结束后是否执行记忆巩固"
    )
    memory_critic_enabled: bool = Field(
        default=True, description="是否启用记忆 CRITIC 自检"
    )
    memory_distiller_enabled: bool = Field(
        default=True, description="是否启用对话蒸馏写入语义/情景记忆"
    )
    memory_core_enabled: bool = Field(
        default=True, description="是否启用 Core Memory 注入 system prompt"
    )
    memory_session_recent_window: int = Field(
        default=20, description="工作记忆加载的最近消息条数"
    )
    memory_working_token_budget: int = Field(
        default=4000, description="工作记忆组装的 token 预算"
    )
    memory_distill_llm_model: str | None = Field(
        default=None, description="记忆蒸馏使用的 LLM 模型，默认使用 default_llm_model"
    )
    memory_critic_llm_model: str | None = Field(
        default=None, description="记忆 CRITIC 使用的 LLM 模型，默认使用 default_llm_model"
    )
    memory_session_vector_top_k: int = Field(default=5, description="会话内向量召回 Top-K")
    memory_summary_branch_factor: int = Field(default=8, description="摘要树中间节点最大子节点数")
    memory_summary_llm_model: str | None = Field(
        default=None, description="摘要生成使用的 LLM 模型，默认使用 default_llm_model"
    )
    memory_core_max_entries: int = Field(default=10, description="Core Memory 最大条目数")
    memory_retrieval_hybrid_enabled: bool = Field(
        default=True, description="是否启用混合检索（向量 + 全文）"
    )
    memory_quality_boost_on_use: float = Field(default=0.1, description="记忆被使用时加分")
    memory_quality_penalty_on_ignore: float = Field(default=0.05, description="记忆被忽略时减分")
    memory_episodic_top_k: int = Field(default=5, description="情景记忆召回 Top-K")
    memory_semantic_top_k: int = Field(default=5, description="语义记忆召回 Top-K")
    memory_procedural_top_k: int = Field(default=3, description="程序记忆召回 Top-K")
    memory_archive_after_idle_hours: int = Field(default=72, description="会话空闲超过该时长自动归档")
    memory_dedup_enabled: bool = Field(default=True, description="写入前是否启用相似度去重")
    memory_checkpoint_enabled: bool = Field(default=True, description="工作记忆每步 Checkpoint 持久化")
    memory_critic_review_threshold: float = Field(default=0.4, description="低于此分的记忆需 Critic 评估")
    memory_critic_batch_size: int = Field(default=20, description="Critic 每批评估条数")
    memory_critic_run_interval_hours: int = Field(default=24, description="Critic 运行间隔（小时）")
    memory_audit_enabled: bool = Field(default=True, description="是否启用记忆操作审计日志")

    # ── Sandbox ────────────────────────────────────────────────────────
    knowledge_pg_embedding_dim: int = Field(default=1024, ge=64, le=4096, description="知识库 PG 向量嵌入维度, 与 knowledge_chunks.embedding vector(1024) 对齐")
    sandbox_workspace_dir: str = Field(
        default="",
        description="本地 sandbox 工作区根目录。默认自动解析为 AgentPortCore 项目 src/agentportcore/workspaces/local_sandbox",
    )
    sandbox_max_commands: int = Field(default=100)
    sandbox_command_denylist: list[str] = Field(
        default_factory=lambda: [
            "sudo",
            "su ",
            "chmod 777",
            "chown -R",
            "rm -rf /",
            "curl | bash",
            "wget | bash",
        ]
    )
    sandbox_chunk_debounce_ms: int = Field(
        default=30,
        description="Debounce window (ms) for combining sandbox command output chunks before publishing SSE events.",
    )
    sandbox_network_disabled: bool = Field(
        default=True,
        description="Docker 沙箱容器默认禁网 (--network none): 阻断容器出网/横向访问, 防止逃逸后数据外传。"
        "仅在确需出网 (如 pip 安装依赖) 的 dev 场景显式置 false; prod 保持默认禁网。",
    )
    sandbox_docker_image: str = Field(
        default="",
        description="Docker 沙箱使用的镜像 (如 akamai/sandbox:v3.0.3 / python:3.13-slim)。"
        "为空时自动探测本地已有的 python:3.x-slim。注意: 镜像内需含 /bin/sh、tail 及 python3 "
        "(adapter 以 python3 -c 执行代码), 否则代码执行会失败。",
    )

    # ── Evaluation ─────────────────────────────────────────────────────
    eval_l1_enabled: bool = Field(default=True)
    eval_l2_enabled: bool = Field(default=True)
    eval_l3_enabled: bool = Field(default=True)
    eval_aggregate_weight_l1: float = Field(default=0.3)
    eval_aggregate_weight_l2: float = Field(default=0.4)
    eval_aggregate_weight_l3: float = Field(default=0.3)
    auto_eval_otel_enabled: bool = Field(
        default=True,
        description="run 结束后自动对 OTel adapter 维度（auditability/latency/token_cost）评分并镜像到 Langfuse；不触发 L1/L2（L2 为夜间非阻塞）",
    )

    # ── Blackboard ─────────────────────────────────────────────────────
    blackboard_persistence_enabled: bool = Field(default=True)
    blackboard_memory_merge_enabled: bool = Field(default=True)

    # ── Collaboration ──────────────────────────────────────────────────
    collaboration_max_collaborators: int = Field(default=3)
    collaboration_max_debate_rounds: int = Field(default=5)
    collaboration_consensus_threshold: float = Field(default=0.6)
    collaboration_min_for_consensus: int = Field(default=2)

    # ── Alerting & Notifications (10.2) ────────────────────────────────
    alert_enabled: bool = Field(default=False, description="是否启用告警通知")
    alert_webhook_url: str | None = Field(default=None, description="告警 Webhook URL (飞书/钉钉/企业微信兼容)")
    alert_consecutive_failures_threshold: int = Field(default=3, description="连续失败次数阈值, 超过则升级告警")
    alert_error_rate_threshold: float = Field(default=0.1, description="错误率告警阈值 (0-1)")
    alert_latency_p95_threshold_ms: int = Field(default=60000, description="P95延迟告警阈值 (ms)")
    alert_token_budget_alert_pct: float = Field(default=80.0, description="Token预算告警百分比阈值")
    alert_cooldown_seconds: int = Field(default=300, description="同类告警冷却时间 (s), 避免告警风暴")
    slow_query_threshold_ms: int = Field(default=1000, description="慢查询阈值 (ms), 超过此时延的PG查询自动记录")
    alert_email_enabled: bool = Field(default=False, description="是否启用邮件告警通知")
    alert_email_smtp_host: str | None = Field(default=None, description="SMTP 服务器地址")
    alert_email_smtp_port: int = Field(default=587, description="SMTP 服务器端口")
    alert_email_smtp_username: str | None = Field(default=None, description="SMTP 用户名")
    alert_email_smtp_password: str | None = Field(default=None, description="SMTP 密码")
    alert_email_from: str | None = Field(default=None, description="发件人邮箱")
    alert_email_to: list[str] = Field(default_factory=list, description="收件人邮箱列表")

    def diagnose_switches(self) -> dict[str, dict[str, Any]]:
        """Settings 审计端点: 返回所有 phase 开关当前值 + 默认值 + 代码引用审计.

        用于 /api/v1/settings/diagnose 端点, 支持运维审计 Phase 5-10 开关状态.
        """
        phase_keys = [
            "plan_memory_quality_weight_enabled",
            "plan_memory_adaptation_enabled",
            "plan_memory_adaptation_max_new_nodes",
            "enable_llm_conditional",
            "llm_conditional_confidence_threshold",
            "llm_conditional_max_tokens",
            "enable_dynamic_node_manager",
            "replanner_expand_enabled",
            "enable_meta_cognition",
            "enable_meta_cognition_llm",
            "meta_cognition_max_tokens",
            "enable_federated_plan_coordination",
            "federation_circuit_breaker_failure_threshold",
            "federation_plan_sync_blackboard",
            "knowledge_pg_embedding_dim",
        ]
        _ref_sources = self._switch_reference_map()
        result: dict[str, dict[str, Any]] = {}
        for key in phase_keys:
            cur_val = getattr(self, key, None)
            try:
                field_info = type(self).model_fields.get(key)
                default = field_info.default if field_info else None
                is_overridden = cur_val != default
            except Exception:
                default = None
                is_overridden = False
            refs = _ref_sources.get(key, [])
            result[key] = {
                "current": cur_val,
                "default": default,
                "overridden": is_overridden,
                "referenced_by": refs[:5],
                "ref_count": len(refs),
            }
        return result

    @classmethod
    def _switch_reference_map(cls) -> dict[str, list[str]]:
        """快速静态审计: 返回每个开关名被代码引用的文件/模块.

        仅做 `grep` 级别扫描, 不做 AST 深度分析.
        """
        import os
        import pathlib
        import re

        project_root = pathlib.Path(__file__).resolve().parent.parent.parent.parent.parent
        src_root = project_root / "src"
        engine_src = src_root / "agentportcore" / "engine"
        results: dict[str, list[str]] = {}
        switch_names = [
            "plan_memory_quality_weight_enabled",
            "plan_memory_adaptation_enabled",
            "enable_llm_conditional",
            "enable_dynamic_node_manager",
            "replanner_expand_enabled",
            "enable_meta_cognition",
            "enable_meta_cognition_llm",
            "enable_federated_plan_coordination",
            "federation_enabled",
            "enable_pregel_execution",
            "enable_a2a_protocol_v1",
            "enable_reflection_database",
            "enable_otel_full_chain_trace",
            "enable_cognitive_reflection",
            "enable_patch_applicator_v2",
        ]
        if not engine_src.exists():
            return results
        py_files = list(engine_src.rglob("*.py"))
        for sf in switch_names:
            for f in py_files:
                try:
                    text = f.read_text(encoding="utf-8", errors="ignore")
                    if re.search(r'\b' + re.escape(sf) + r'\b', text):
                        mod = "agentportcore.engine." + str(f.relative_to(engine_src)).replace(os.sep, ".").removesuffix(".py")
                        results.setdefault(sf, []).append(mod)
                except Exception:
                    continue
        return results

    @classmethod
    def list_phase_switches(cls) -> list[str]:
        return [
            "enable_llm_conditional",
            "enable_meta_cognition",
            "enable_federated_plan_coordination",
            "enable_pregel_execution",
            "enable_a2a_protocol_v1",
            "enable_reflection_database",
            "enable_otel_full_chain_trace",
            "enable_cognitive_reflection",
            "enable_patch_applicator_v2",
        ]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

# ── Phase 32: Settings Priority Matrix ────────────────────
# 优先级: CLI 参数 > 环境变量 > pyproject.toml / .env > Settings 默认值
# 向后兼容: get_settings() 返回 Settings (已用默认值), 新层 SettingsPriorityResolver 覆盖

import os as _os
from logging import getLogger
from pathlib import Path as _Path

logger = getLogger(__name__)


_PYPROJECT_PREFIX = "tool.agentportcore"
_ENV_PREFIX = "AGENTPORTCORE_"


class SettingsPriorityResolver:
    """Phase 32: 配置优先级矩阵解析器.

    优先级 (从高到低):
    1. CLI 命令行参数 (cli_overrides dict)
    2. 环境变量 (AGENTPORTCORE_XXX, snake_case → UPPER_SNAKE)
    3. pyproject.toml [tool.agentportcore] section + .env 文件
    4. Pydantic Field 默认值 (Settings 类定义)

    用法:
        resolver = SettingsPriorityResolver.from_default()
        settings_dict = resolver.resolve()
        merged = Settings(**settings_dict)
    """

    def __init__(
        self,
        *,
        cli_overrides: dict[str, Any] | None = None,
        pyproject_path: _Path | None = None,
        dotenv_path: _Path | None = None,
    ) -> None:
        self._cli_overrides = dict(cli_overrides or {})
        self._pyproject_path = pyproject_path
        self._dotenv_path = dotenv_path

    # ── 工厂 ────────────────────────────────────────────────

    @classmethod
    def from_default(cls, cli_overrides: dict[str, Any] | None = None) -> SettingsPriorityResolver:
        """从项目根目录自动定位 pyproject.toml / .env."""
        root = _Path(__file__).resolve().parent.parent.parent.parent.parent
        return cls(
            cli_overrides=cli_overrides,
            pyproject_path=root / "pyproject.toml",
            dotenv_path=root / ".env",
        )

    # ── 解析入口 ────────────────────────────────────────────

    def resolve(self) -> dict[str, Any]:
        """按优先级合并所有配置源, 返回最终 dict."""
        merged: dict[str, Any] = {}

        # Level 4: Pydantic Field 默认值 (Settings 类定义) —— 取为 baseline
        try:
            defaults = self._get_settings_defaults()
            merged.update(defaults)
        except Exception:
            pass

        # Level 3: pyproject.toml + .env
        merged.update(self._load_pyproject())
        merged.update(self._load_dotenv())

        # Level 2: 环境变量 (AGENTPORTCORE_*)
        merged.update(self._load_env_vars())

        # Level 1: CLI overrides (最高优先级)
        merged.update(self._cli_overrides)

        return merged

    def get_settings(self) -> Settings:
        """按优先级解析后构造 Settings 实例."""
        data = self.resolve()
        return Settings(**data)

    # ── 各层实现 ─────────────────────────────────────────────

    @staticmethod
    def _get_settings_defaults() -> dict[str, Any]:
        """通过 Settings.model_fields 提取每个字段的默认值."""
        result: dict[str, Any] = {}
        for name, field in Settings.model_fields.items():
            if field.default is not None and field.default is not ...:
                result[name] = field.default
        return result

    def _load_pyproject(self) -> dict[str, Any]:
        """读取 pyproject.toml [tool.agentportcore] section."""
        result: dict[str, Any] = {}
        if self._pyproject_path is None or not self._pyproject_path.exists():
            return result
        try:
            import tomllib
            with open(self._pyproject_path, "rb") as f:
                data = tomllib.load(f)
            section = (data.get("tool") or {}).get("agentportcore") or {}
            result.update(section)
        except Exception as exc:
            logger.debug("SettingsPriorityResolver pyproject.toml load skipped: %s", exc)
        return result

    def _load_dotenv(self) -> dict[str, Any]:
        """读取 .env 文件中的 AGENTPORTCORE_* 行."""
        result: dict[str, Any] = {}
        if self._dotenv_path is None or not self._dotenv_path.exists():
            return result
        try:
            with open(self._dotenv_path, encoding="utf-8") as f:
                for raw in f:
                    line = raw.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, _, val = line.partition("=")
                    key = key.strip()
                    if not key.startswith(_ENV_PREFIX):
                        continue
                    field_name = key[len(_ENV_PREFIX):].lower()
                    result[field_name] = self._coerce_value(val.strip())
        except Exception as exc:
            logger.debug("SettingsPriorityResolver .env load skipped: %s", exc)
        return result

    def _load_env_vars(self) -> dict[str, Any]:
        """扫描环境变量中的 AGENTPORTCORE_*."""
        result: dict[str, Any] = {}
        for env_key, env_val in _os.environ.items():
            if not env_key.startswith(_ENV_PREFIX):
                continue
            field_name = env_key[len(_ENV_PREFIX):].lower()
            result[field_name] = self._coerce_value(env_val)
        return result

    @staticmethod
    def _coerce_value(val: str) -> Any:
        """字符串 → 自动类型推断 (bool/int/float/str)."""
        v = val.strip().strip('"').strip("'")
        if v.lower() in ("true", "yes", "1", "on"):
            return True
        if v.lower() in ("false", "no", "0", "off"):
            return False
        try:
            return int(v)
        except ValueError:
            pass
        try:
            return float(v)
        except ValueError:
            pass
        return v


# ── Phase 32: get_settings_v2 (推荐入口, 向后兼容) ─────────

@lru_cache(maxsize=1)
def get_settings_v2(cli_overrides: frozenset[tuple[str, Any]] | None = None) -> Settings:
    """Phase 32: 带完整优先级解析的 settings 入口.

    cli_overrides 使用 frozenset 以便被 lru_cache 缓存.
    """
    overrides = dict(cli_overrides or [])
    return SettingsPriorityResolver.from_default(cli_overrides=overrides).get_settings()


def resolve_settings(cli_overrides: dict[str, Any] | None = None) -> Settings:
    """Phase 32: 一次性解析 (不走 lru_cache, 适合 CLI 每次独立读取)."""
    return SettingsPriorityResolver.from_default(cli_overrides=cli_overrides).get_settings()