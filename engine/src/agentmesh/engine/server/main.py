from __future__ import annotations

from dotenv import load_dotenv

load_dotenv()

import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from loguru import logger

AGENTMESH_VERSION = "0.2.0"
from typing import TYPE_CHECKING

from agentmesh.engine.config.settings import get_settings
from agentmesh.engine.infrastructure.observability.metrics import metrics
from agentmesh.engine.server.constants import SERVER_START_TIME as START_TIME
from agentmesh.engine.server.middleware import TenantContextMiddleware
from agentmesh.engine.server.schemas import (
    HealthResponse,
    StandardError,
)
from agentmesh.engine.server.startup import (
    init_agents,
    init_database,
    init_domain_services,
    init_knowledge_extensions,
    init_observability,
    init_protocol_stack,
    init_runtime,
    register_builtin_tools,
    shutdown_all,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    is_worker = settings.process_role in ("worker", "all")
    is_api = settings.process_role in ("api", "all")
    logger.info(
        f"starting AgentMesh server v{AGENTMESH_VERSION} on {settings.app_host}:{settings.app_port} "
        f"(process_role={settings.process_role}, api={is_api}, worker={is_worker})"
    )
    metrics.incr("server_startup")

    init_observability(settings)

    try:
        await init_database()
    except Exception as exc:
        logger.warning(f"init_database failed (no Postgres?): {exc}")

    try:
        await init_knowledge_extensions()
    except Exception as exc:
        logger.warning(f"init_knowledge_extensions skipped: {exc}")

    try:
        await init_agents()
    except Exception as exc:
        logger.error(f"init_agents failed: {exc}")

    try:
        await init_domain_services()
    except Exception as exc:
        logger.warning(f"init_domain_services skipped (no Postgres?): {exc}")

    try:
        await register_builtin_tools()
    except Exception as exc:
        logger.warning(f"register_builtin_tools skipped: {exc}")

    try:
        await init_protocol_stack(settings)
    except Exception as exc:
        logger.warning(f"init_protocol_stack skipped: {exc}")

    try:
        await init_runtime(settings, is_worker=is_worker)
    except Exception as exc:
        logger.warning(f"init_runtime skipped: {exc}")

    yield

    logger.info("shutting down AgentMesh server")
    await shutdown_all()
    metrics.set_gauge("server_uptime_seconds", time.time() - START_TIME)


app = FastAPI(
    title="AgentMesh",
    description=f"""Multi-agent orchestration platform v{AGENTMESH_VERSION}

2026 标准协议栈: AG-UI / A2A / MCP (AAIF 治理框架)
架构: LangGraph StateGraph + Deep Agents + 自研 Asyncio 调度器 + PostgreSQL 单库
核心特性: 四层安全闸门 + CAS租约 + DAG自适应执行 + Agent-Flow确定性流程 + LLM动态重规划
部署: API/Worker 进程分离 + PostgreSQL LISTEN/NOTIFY 分布式调度""",
    version=AGENTMESH_VERSION,
    lifespan=lifespan,
)

_cors_raw = get_settings().cors_origins.strip()
_cors_origins = ["*"] if _cors_raw == "*" else [o.strip() for o in _cors_raw.split(",") if o.strip()]
if _cors_origins == ["*"]:
    logger.warning("CORS wildcard (allow_origins='*') — configure specific origins for production")
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(TenantContextMiddleware)


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    uptime = time.time() - START_TIME
    return HealthResponse(
        status="ok",
        version=AGENTMESH_VERSION,
        uptime_seconds=uptime,
    )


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


from agentmesh.engine.server.routers import API_ROUTERS, PROTOCOL_ROUTERS

for _router in API_ROUTERS:
    app.include_router(_router, prefix="/v1")

for _router in PROTOCOL_ROUTERS:
    app.include_router(_router)
