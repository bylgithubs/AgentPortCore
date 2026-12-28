from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from agentportcore.engine import __version__
from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.infrastructure.observability.metrics import metrics
from agentportcore.engine.server.constants import SERVER_START_TIME as START_TIME
from agentportcore.engine.server.middleware import RateLimitMiddleware, RequestIdMiddleware, TenantContextMiddleware
from agentportcore.engine.server.schemas import (
    HealthResponse,
    StandardError,
)
from agentportcore.engine.server.startup import (
    init_agents,
    init_database,
    init_domain_services,
    init_knowledge_extensions,
    init_observability,
    init_protocol_stack,
    init_runtime,
    init_skills,
    register_all_tools,
    shutdown_all,
)
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from loguru import logger


def _assert_schema_isolation(settings) -> None:
    if not settings.schema_isolation_enabled or settings.tenant_mode != "multi":
        return
    schemas = settings.product_schemas
    assert len(schemas) >= 2, f"at least 2 product schemas required in multi-tenant mode, got {len(schemas)}"
    assert len(set(schemas)) == len(schemas), f"duplicate schemas detected: {schemas}"
    core = "agentportcore"
    assert core in schemas, f"core schema '{core}' must be in product_schemas: {schemas}"
    logger.info("schema isolation verified: %s", schemas)


_DEFAULT_JWT_SECRET = "change-me-in-production-please-use-a-long-random-string"


def _collect_security_findings(settings) -> tuple[list[str], list[str]]:
    """收集安全配置差距, 返回 (fatal, warnings). (7.10 / 7.20)."""
    fatal: list[str] = []
    warnings: list[str] = []
    if not settings.jwt_secret or settings.jwt_secret == _DEFAULT_JWT_SECRET:
        fatal.append("jwt_secret 使用了默认占位值, prod 必须通过 AGENTPORTCORE_JWT_SECRET 覆盖")
    if not settings.secret_master_key:
        fatal.append("secret_master_key 未配置, prod 必须设置 AGENTPORTCORE_SECRET_MASTER_KEY (Fernet 主密钥)")
    # 7.6 TDE 兜底: paradeDB:pg18 无 pg_tde, 敏感列依赖 pgcrypto app.key; prod 必须可解析
    try:
        from agentportcore.engine.infrastructure.secret_manager import get_pg_app_key

        if not get_pg_app_key():
            fatal.append("pgcrypto app.key 不可用 (无 PG_APP_KEY 且无 secret_master_key), prod 拒绝启动 (7.6)")
    except Exception as exc:
        fatal.append(f"pgcrypto app.key 解析失败: {exc} (7.6)")
    from agentportcore.engine.infrastructure.secret_manager import _ADAPTERS
    from agentportcore.engine.infrastructure.secret_manager import is_prod as _is_prod_env
    impl = getattr(settings, "secret_manager_impl", "local") or "local"
    if impl not in _ADAPTERS:
        fatal.append(f"secret_manager_impl={impl!r} 未注册, 可选: {sorted(_ADAPTERS)}")
    elif impl == "kms":
        # kms 基类未被子类覆盖 → 选中即 fail-close (不允许用占位适配器跑 prod)
        from agentportcore.engine.infrastructure.secret_manager import KmsSecretManager
        if _ADAPTERS.get("kms") is KmsSecretManager:
            fatal.append("secret_manager_impl=kms 但未注册具体云 KMS 适配器 (register_secret_manager_adapter)")
    if _is_prod_env(getattr(settings, "app_env", "prod")) and impl != "local" and impl not in _ADAPTERS:
        fatal.append(f"prod 下 secret_manager_impl={impl!r} 未注册, 拒绝启动")
    if settings.dev_skip_mfa:
        fatal.append("dev_skip_mfa 在 prod 环境不允许开启 (7.8.6)")
    if settings.dev_fixed_token:
        fatal.append("dev_fixed_token 在 prod 环境不允许配置 (7.8.6)")
    if not settings.mcp_server_auth_required:
        fatal.append("mcp_server_auth_required 在 prod 环境不允许关闭 (7.8.5/7.8.8, MCP 端点禁止裸奔)")
    # 7.20.2 dev_fail_open 仅非 prod 生效
    if getattr(settings, "dev_fail_open", False):
        fatal.append("dev_fail_open 在 prod 环境不允许开启, 授权异常必须 fail-close (7.7.6/7.20.2)")
    # 7.20 dev_authz_deny_pg_recheck 仅非 prod 生效 (prod 下 authz 必须权威)
    if getattr(settings, "dev_authz_deny_pg_recheck", False):
        fatal.append("dev_authz_deny_pg_recheck 在 prod 环境不允许开启, authz 必须权威 (7.20)")
    # 7.20.5 prod 强制走独立授权服务
    adapter_impl = getattr(settings, "permission_adapter_impl", "postgres")
    if adapter_impl != "authz_service":
        fatal.append(
            f"permission_adapter_impl={adapter_impl!r} 在 prod 必须为 'authz_service' "
            "(独立授权服务 SpiceDB+OPA, 7.20.5)"
        )
    # 7.16.4 ABAC prod 必须 enforce (动态约束链路不可降级/关闭)
    abac_mode = getattr(settings, "authz_service_abac_mode", "off")
    if abac_mode != "enforce":
        fatal.append(
            f"authz_service_abac_mode={abac_mode!r}, prod 必须设为 'enforce' (7.16.4 ABAC 动态约束链路不可关闭)"
        )
    # CORS
    cors = getattr(settings, "cors_origins", "*")
    if cors.strip() == "*":
        warnings.append("cors_origins='*' 通配, prod 应配置具体域名并开启 cors_strict_production (7.20.5)")
    return fatal, warnings


def _assert_production_security(settings) -> None:
    """prod 环境安全弱配置拒绝启动 (7.10 / 7.20).

    - prod: fatal → 拒绝启动; warnings → 告警.
    - 非 prod: fatal/warnings 均只告警不退出, 让开发者提前看到 prod 风险;
      dev_skip_production_assertions=True 可静默跳过 (仅非 prod 生效).
    """
    is_prod = settings.app_env == "prod"
    skip = bool(getattr(settings, "dev_skip_production_assertions", False))
    if is_prod and skip:
        logger.warning("dev_skip_production_assertions 在 APP_ENV=prod 下被忽略 (7.20.5)")
        skip = False
    if skip:
        return
    fatal, warnings = _collect_security_findings(settings)
    for w in warnings:
        logger.warning(f"[security-config] {w}")
    if not fatal:
        return
    if is_prod:
        msg = "生产环境安全校验失败, 拒绝启动:\n  - " + "\n  - ".join(fatal)
        logger.critical(msg)
        import sys

        sys.exit(msg)
    logger.warning(
        "检测到 prod 安全配置差距 (当前非 prod 环境, 仅告警不退出):\n  - " + "\n  - ".join(fatal)
    )


def _log_security_config_summary(settings) -> None:
    """启动时打印安全配置摘要 (7.20.5.3), prod 强制项不满足时醒目提示."""
    is_prod = settings.app_env == "prod"
    tag = "PROD" if is_prod else settings.app_env.upper()

    def _row(name: str, value: object, warn: str = "") -> str:
        return f"[{tag}] {name}={value}" + (f"  ⚠ {warn}" if warn else "")

    lines = [
        _row("app_env", settings.app_env),
        _row(
            "permission_adapter_impl", settings.permission_adapter_impl,
            "prod 必须 authz_service" if is_prod and settings.permission_adapter_impl != "authz_service" else "",
        ),
        _row(
            "authz_service_abac_mode", settings.authz_service_abac_mode,
            "prod 建议 enforce" if is_prod and settings.authz_service_abac_mode != "enforce" else "",
        ),
        _row("authz_service_shadow_enabled", settings.authz_service_shadow_enabled),
        _row("authz_cache_enabled", settings.authz_cache_enabled),
        _row("authz_token_revocation_enabled", settings.authz_token_revocation_enabled),
        _row("authz_risk_detection_enabled", settings.authz_risk_detection_enabled),
        _row("mcp_server_auth_required", settings.mcp_server_auth_required),
        _row(
            "dev_fail_open", settings.dev_fail_open,
            "仅非 prod 生效" if settings.dev_fail_open else "",
        ),
        _row(
            "dev_authz_deny_pg_recheck", settings.dev_authz_deny_pg_recheck,
            "仅非 prod 生效" if settings.dev_authz_deny_pg_recheck else "",
        ),
        _row("dev_preset_accounts", settings.dev_preset_accounts),
        _row("dev_skip_mfa", settings.dev_skip_mfa),
        _row("dev_fixed_token", "<set>" if settings.dev_fixed_token else ""),
        _row("cors_origins", settings.cors_origins),
        _row("schema_isolation_enabled", settings.schema_isolation_enabled),
        _row("tenant_mode", settings.tenant_mode),
        _row("rls_policies_auto_create", settings.rls_policies_auto_create),
    ]
    logger.info("===== Security Config Summary (7.20.5.3) =====\n  " + "\n  ".join(lines))


async def _warn_legacy_weak_accounts(settings) -> None:
    """prod 启动时检测遗留弱口令预置账号并告警 (7.20.3)."""
    if settings.app_env != "prod":
        return
    try:
        from agentportcore.engine.domain.stable.services.auth_service import get_auth_service
        from agentportcore.engine.infrastructure.postgres.user_repository import UserRepository

        repo = UserRepository()
        auth_service = get_auth_service()
        suspects = [("admin123", "admin123"), ("user123", "user123")]
        found: list[str] = []
        for username, weak_pwd in suspects:
            user = await repo.get_by_username(username, "global")
            if user and auth_service.verify_password(weak_pwd, user.password_hash):
                found.append(username)
        if found:
            logger.critical(
                f"[security] prod 检测到遗留弱口令预置账号: {found}, 请立即修改或删除 (7.20.3)"
            )
    except Exception as exc:
        logger.debug(f"_warn_legacy_weak_accounts skipped: {exc}")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    _assert_schema_isolation(settings)
    _assert_production_security(settings)
    _log_security_config_summary(settings)
    try:
        from agentportcore.engine.domain.dynamic.ports.port_schema_contract import check_port_schema_alignment

        check_port_schema_alignment()
    except Exception as exc:
        logger.debug(f"port_schema_contract check skipped: {exc}")
    is_worker = settings.process_role in ("worker", "all")
    is_api = settings.process_role in ("api", "all")
    logger.info(
        f"starting AgentPortCore server v{__version__} on {settings.app_host}:{settings.app_port} "
        f"(process_role={settings.process_role}, api={is_api}, worker={is_worker})"
    )
    metrics.incr("server_startup")

    init_observability(settings, app)

    try:
        await init_database()
    except Exception as exc:
        logger.warning(f"init_database failed (no Postgres?): {exc}")
    # 权限矩阵动态化: 启动时加载 4 张配置表到内存 (失败回退代码常量, 不阻断启动),
    # 并启动 Pub/Sub 监听, 使其他实例的矩阵变更能同步刷新本实例缓存.
    try:
        from agentportcore.engine.infrastructure.authz.matrix_store import (
            matrix_store,
            start_matrix_refresh_listener,
        )

        await matrix_store.refresh()
        await start_matrix_refresh_listener()
    except Exception as exc:
        logger.debug(f"[authz] matrix store init skipped (fallback to code constants): {exc}")
    await _warn_legacy_weak_accounts(settings)
    if settings.rls_policies_auto_create:
        try:
            from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import (
                ensure_rls_policies,
            )

            await ensure_rls_policies()
            logger.info("[rls] RLS policies ensured at startup (7.7.5)")
        except Exception as exc:
            if settings.app_env == "prod":
                logger.critical(f"[rls] ensure_rls_policies failed in prod, abort startup: {exc}")
                import sys

                sys.exit(1)
            logger.warning(f"[rls] ensure_rls_policies skipped (non-prod): {exc}")

    try:
        await init_knowledge_extensions()
    except Exception as exc:
        logger.warning(f"init_knowledge_extensions skipped: {exc}")

    try:
        await init_agents()
    except Exception as exc:
        logger.error(f"init_agents failed: {exc}")

    try:
        init_skills()
    except Exception as exc:
        logger.warning(f"init_skills skipped: {exc}")

    try:
        await init_domain_services()
    except Exception as exc:
        logger.warning(f"init_domain_services skipped (no Postgres?): {exc}")

    try:
        await register_all_tools()
    except Exception as exc:
        logger.warning(f"register_all_tools skipped: {exc}")

    try:
        await init_protocol_stack(settings)
    except Exception as exc:
        logger.warning(f"init_protocol_stack skipped: {exc}")

    try:
        await init_runtime(settings, is_worker=is_worker)
    except Exception as exc:
        logger.warning(f"init_runtime skipped: {exc}")

    try:
        from agentportcore.engine.infrastructure.object_store.factory import warmup_object_store

        await warmup_object_store()
    except Exception as exc:
        logger.error(f"object_store warmup fatal: {exc}")

    if settings.process_role == "api":
        try:
            from agentportcore.engine.infrastructure.event_bus import event_bus as _event_bus

            if hasattr(_event_bus, "start_listener"):
                await _event_bus.start_listener()
                logger.info("[PgEventBus] run_event listener started (api role)")
        except Exception as exc:
            logger.warning(f"event_bus listener start skipped: {exc}")

    yield

    try:
        from agentportcore.engine.infrastructure.event_bus import event_bus as _event_bus

        if hasattr(_event_bus, "stop_listener"):
            await _event_bus.stop_listener()
    except Exception as exc:
        logger.debug(f"event_bus listener stop skipped: {exc}")

    logger.info("shutting down AgentPortCore server")
    await shutdown_all()
    metrics.set_gauge("server_uptime_seconds", time.time() - START_TIME)


app = FastAPI(
    title="AgentPortCore",
    description=f"""Multi-agent orchestration platform v{__version__}

2026 标准协议栈: AG-UI / A2A / MCP (AAIF 治理框架)
架构: LangGraph StateGraph + Deep Agents + 自研 Asyncio 调度器 + PostgreSQL 单库
核心特性: 四层安全闸门 + CAS租约 + DAG自适应执行 + Agent-Flow确定性流程 + LLM动态重规划
部署: API/Worker 进程分离 + PostgreSQL LISTEN/NOTIFY 分布式调度""",
    version=__version__,
    lifespan=lifespan,
)

_settings = get_settings()
_cors_raw = _settings.cors_origins.strip()
_cors_origins = ["*"] if _cors_raw == "*" else [o.strip() for o in _cors_raw.split(",") if o.strip()]
if _cors_origins == ["*"]:
    if _settings.cors_strict_production:
        logger.critical("CORS wildcard allow_origins='*' 在 strict production 模式下被拒绝 — 请配置具体 AGENTPORTCORE_CORS_ORIGINS")
        import sys
        sys.exit(1)
    logger.warning("CORS wildcard (allow_origins='*') — configure specific origins for production")
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(RequestIdMiddleware)

if _settings.rate_limit_enabled:
    app.add_middleware(
        RateLimitMiddleware,
        default_rpm=_settings.rate_limit_default_rpm,
        redis_url=_settings.rate_limit_redis_url,
    )
    logger.info(f"RateLimitMiddleware enabled: {_settings.rate_limit_default_rpm} RPM per tenant+uid (IP fallback)")

app.add_middleware(TenantContextMiddleware)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    req_id = getattr(request.state, "request_id", None)
    logger.exception(f"Unhandled exception on {request.method} {request.url.path}: {exc}")
    return JSONResponse(
        status_code=500,
        content=StandardError(
            code="INTERNAL_ERROR",
            message="服务器内部错误",
            request_id=req_id,
        ).model_dump(),
    )


from fastapi.exceptions import RequestValidationError as _RequestValidationError
from starlette.exceptions import HTTPException as _HTTPException

_PYDANTIC_MSG_MAP = {
    "Field required": "该字段必填",
    "Input should be a valid string": "请输入有效的字符串",
    "Input should be a valid integer": "请输入有效的整数",
    "Input should be a valid number": "请输入有效的数字",
    "Input should be a valid boolean": "请输入有效的布尔值",
    "Input should be a valid list": "请输入有效的列表",
    "Input should be a valid dictionary": "请输入有效的字典",
    "Input should be a valid email address": "请输入有效的邮箱地址",
    "String should have at least": "字符串长度不能少于",
    "String should have at most": "字符串长度不能超过",
}


def _translate_pydantic_msg(msg: str) -> str:
    for en, zh in _PYDANTIC_MSG_MAP.items():
        if msg == en:
            return zh
        if msg.startswith(en):
            return zh + msg[len(en):]
    return msg


@app.exception_handler(_RequestValidationError)
async def validation_exception_handler(request: Request, exc: _RequestValidationError) -> JSONResponse:
    req_id = getattr(request.state, "request_id", None)
    errors = []
    for e in exc.errors():
        msg = e.get("msg", "")
        if msg.startswith("Value error, "):
            msg = msg[len("Value error, "):]
        msg = _translate_pydantic_msg(msg)
        errors.append({
            "loc": list(e.get("loc", [])),
            "msg": msg,
            "type": e.get("type", ""),
        })
    first_msg = errors[0]["msg"] if errors else "请求参数校验失败"
    return JSONResponse(
        status_code=422,
        content={
            "code": "VALIDATION_ERROR",
            "message": first_msg,
            "detail": errors,
            "request_id": req_id,
        },
    )


@app.exception_handler(_HTTPException)
async def http_exception_handler(request: Request, exc: _HTTPException) -> JSONResponse:
    req_id = getattr(request.state, "request_id", None)
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "code": f"HTTP_{exc.status_code}",
            "message": exc.detail if isinstance(exc.detail, str) else "HTTP error",
            "request_id": req_id,
        },
    )


_HEALTH_CACHE_TTL = 30.0
_health_cache: dict | None = None
_health_cache_ts: float = 0.0


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    global _health_cache, _health_cache_ts
    now = time.time()
    if _health_cache is not None and (now - _health_cache_ts) < _HEALTH_CACHE_TTL:
        return HealthResponse(**_health_cache)

    from agentportcore.engine.infrastructure.object_store.factory import get_object_store_status
    from agentportcore.engine.server.schemas.health_schemas import ObjectStoreStatus

    uptime = now - START_TIME
    os_status_raw = get_object_store_status()
    os_status = ObjectStoreStatus(**os_status_raw)
    overall_status: Literal["ok", "degraded"] = "ok"

    db_health: Literal["ok", "unavailable", "degraded"] = "ok"
    db_version: str | None = None
    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager

        async with db_manager.session() as db:
            from sqlalchemy import text

            await db.execute(text("SELECT 1"))
            try:
                _row = (await db.execute(text(
                    "SELECT version_num FROM agentportcore.alembic_version LIMIT 1"
                ))).fetchone()
                db_version = _row[0] if _row else None
            except Exception:
                pass
    except Exception as exc:
        from loguru import logger

        logger.warning(f"health db probe failed: {exc}")
        db_health = "unavailable"
        overall_status = "degraded"

    db_heads_match: bool | None = None
    if db_version:
        try:
            import subprocess as _sp
            import sys as _sys

            from pathlib import Path as _Path

            _here = _Path(__file__).resolve().parent
            _proot: _Path | None = None
            for _parent in (_here, *_here.parents):
                if (_parent / "alembic.ini").is_file():
                    _proot = _parent
                    break
            if _proot is not None:
                _r = _sp.run(
                    [_sys.executable, "-m", "alembic", "-c", "alembic.ini", "heads"],
                    cwd=str(_proot), capture_output=True, text=True, timeout=30,
                )
                if _r.returncode == 0:
                    _heads = [
                        ln.strip().removesuffix(" (head)").strip()
                        for ln in _r.stdout.splitlines() if ln.strip()
                    ]
                    if _heads:
                        db_heads_match = db_version in _heads
        except Exception:
            pass

    scheduler_health: Literal["ok", "unavailable"] = "ok"
    try:
        from agentportcore.engine.infrastructure.asyncio_scheduler.scheduler import scheduler as _scheduler

        stats = _scheduler.stats()
        if stats.get("running", True) is False:
            scheduler_health = "unavailable"
    except Exception as exc:
        from loguru import logger

        logger.warning(f"health scheduler probe failed: {exc}")
        scheduler_health = "unavailable"

    if os_status.degraded:
        overall_status = "degraded"

    payload = {
        "status": overall_status,
        "version": __version__,
        "uptime_seconds": uptime,
        "database": db_health,
        "scheduler": scheduler_health,
        "object_store": os_status,
        "db_version": db_version,
        "db_heads_match": db_heads_match,
    }
    _health_cache = payload
    _health_cache_ts = now
    return HealthResponse(**payload)


@app.get("/health/live", response_model=HealthResponse)
async def health_live() -> HealthResponse:
    return HealthResponse(
        status="ok",
        version=__version__,
        uptime_seconds=time.time() - START_TIME,
    )


@app.get("/health/ready", response_model=HealthResponse)
async def health_ready():
    from agentportcore.engine.infrastructure.object_store.factory import get_object_store_status
    from agentportcore.engine.server.schemas.health_schemas import ObjectStoreStatus
    from fastapi.responses import JSONResponse

    os_status = ObjectStoreStatus(**get_object_store_status())

    db_health: Literal["ok", "unavailable", "degraded"] = "ok"
    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from sqlalchemy import text
        async with db_manager.session() as db:
            await db.execute(text("SELECT 1"))
    except Exception:
        db_health = "unavailable"

    scheduler_health: Literal["ok", "unavailable"] = "ok"
    try:
        from agentportcore.engine.infrastructure.asyncio_scheduler.scheduler import scheduler as _scheduler
        if _scheduler.stats().get("running", True) is False:
            scheduler_health = "unavailable"
    except Exception:
        scheduler_health = "unavailable"

    ready = (
        db_health == "ok"
        and scheduler_health == "ok"
        and not os_status.degraded
    )

    payload = HealthResponse(
        status="ok" if ready else "degraded",
        version=__version__,
        uptime_seconds=time.time() - START_TIME,
        database=db_health,
        scheduler=scheduler_health,
        object_store=os_status,
    )
    if not ready:
        from agentportcore.engine.infrastructure.observability.alert_service import (
            AlertCategory,
            AlertSeverity,
            fire_and_forget_alert,
        )

        fire_and_forget_alert(
            title="Server readiness degraded",
            message=f"db={db_health}, scheduler={scheduler_health}, object_store_degraded={os_status.degraded}",
            category=AlertCategory.PG_UNAVAILABLE if db_health != "ok" else AlertCategory.WORKER_FAILURE,
            severity=AlertSeverity.CRITICAL,
            extra={"uptime_seconds": int(time.time() - START_TIME)},
        )
        return JSONResponse(status_code=503, content=payload.model_dump())
    return payload


@app.middleware("http")
async def request_timing(request: Request, call_next):
    start = time.time()
    request_id = uuid.uuid4().hex[:12]
    try:
        response = await call_next(request)
        duration = time.time() - start
        metrics.incr("http_requests_total", labels={"method": request.method, "path": request.url.path})
        metrics.observe("http_request_duration_seconds", duration)
        response.headers["X-Request-ID"] = request_id
        return response
    except Exception as exc:
        duration = time.time() - start
        logger.error("request failed: {} {}: {}", request.method, request.url.path, exc, exc_info=True)
        metrics.incr("http_errors_total", labels={"method": request.method, "path": request.url.path})
        return JSONResponse(
            status_code=500,
            content=StandardError(code="INTERNAL_ERROR", message=str(exc)[:500], request_id=request_id).model_dump(),
        )


def _err(code: str, message: str, detail: dict | None = None, status: int = 400, request_id: str | None = None):
    return JSONResponse(
        status_code=status,
        content=StandardError(code=code, message=message, detail=detail, request_id=request_id).model_dump(),
    )


from agentportcore.engine.server.routers import API_ROUTERS, PROTOCOL_ROUTERS

for _router in API_ROUTERS:
    app.include_router(_router, prefix="/v1")

for _router in PROTOCOL_ROUTERS:
    app.include_router(_router)

# Phase 26/31: 动态注册生产级 router (按 Settings 开关)
try:
    from agentportcore.engine.config.settings import get_settings
    _s = get_settings()
    if getattr(_s, "enable_a2a_protocol_v1", False):
        from agentportcore.engine.server.routers import PHASE26_API_ROUTERS
        for _r in PHASE26_API_ROUTERS:
            app.include_router(_r)
        logger.info("Phase 26 A2A Task API routers registered (enable_a2a_protocol_v1=True)")
    _enable_v3 = any(
        getattr(_s, f, False) for f in (
            "enable_pregel_execution", "enable_reflection_database",
            "enable_otel_full_chain_trace", "enable_cognitive_reflection",
            "enable_patch_applicator_v2",
        )
    )
    if _enable_v3:
        from agentportcore.engine.server.routers import PHASE31_API_ROUTERS
        for _r in PHASE31_API_ROUTERS:
            app.include_router(_r)
        logger.info("Phase 31 Frontend V3 API routers registered (Phase25-30 switches enabled)")
except Exception as exc:
    logger.debug("Phase 26/31 dynamic router registration skipped: %s", exc)



def create_app() -> FastAPI:
    """Phase 32: 工厂函数 — 返回全局 FastAPI app 实例 (向后兼容)."""
    return app

if __name__ == "__main__":
    from pathlib import Path

    import uvicorn

    _pkg_root = str(Path(__file__).resolve().parent.parent)
    uvicorn.run(
        "agentportcore.engine.server.main:app",
        host="0.0.0.0",
        port=5050,
        reload=True,
        reload_dirs=[_pkg_root],
    )