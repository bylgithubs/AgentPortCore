"""FastAPI REST Adapter — HTTP API 端点，三层六边形架构 Layer 1 入口。

端点映射:
  POST /v1/run           → EngineOrchestrator.run() 完整编排
  POST /v1/permissions/check  → CoreFacade.permission.check()
  GET  /v1/quota/{agent_slug}/status  → CoreFacade.quota.get_status()
  POST /v1/quota/check   → CoreFacade.quota.check_multi_dimension()
  POST /v1/semantic/decompose  → DynamicPortBundle.semantic.decompose()
  POST /v1/eval          → DynamicPortBundle.intervention.evaluate()
  POST /v1/data/{ns}/*   → CoreFacade.data_model CRUD

硬边界: 只依赖 application.EngineOrchestrator 和 contracts.hexagon_ports,
禁止直连 domain/stable/services 或 domain/dynamic/services.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from agenthexcore.engine.application.engine_orchestrator import (
    EngineOrchestrator,
    RunRequest,
    RunResponse,
)


class PermissionCheckReq(BaseModel):
    subject: str
    action: str
    resource: str


class QuotaCheckReq(BaseModel):
    tokens: int = 0
    calls: int = 1
    duration_s: float = 0.0
    concurrency: int = 1


class DecomposeReq(BaseModel):
    user_input: str


class EvalReq(BaseModel):
    query: str
    result: str
    level: str = Field(default="l1", pattern="^(l1|l2|l3|all)$")


class DataSaveReq(BaseModel):
    key: str
    data: Any


class DataQueryReq(BaseModel):
    filter_expr: dict[str, Any] | None = None


def create_app() -> FastAPI:
    app = FastAPI(
        title="AgentHexCore Engine API",
        version="2.0.0",
        description="三层六边形架构 — 稳定域 CoreFacade + 动态域 DynamicPortBundle 双核心",
    )
    orchestrator = EngineOrchestrator()

    try:
        from agenthexcore.contracts.observability.otel_setup import (
            setup_otel,
            instrument_fastapi,
        )

        if setup_otel():
            instrument_fastapi(app)
    except Exception:
        pass

    @app.get("/health", tags=["System"], summary="健康检查")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "architecture": "hexagon-3-layer", "version": "2.0.0"}

    @app.get("/metrics", tags=["Observability"], summary="Prometheus metrics 端点")
    async def metrics() -> PlainTextResponse:
        from agenthexcore.contracts.observability.metrics import ensure_metrics

        ensure_metrics()
        from prometheus_client import generate_latest

        return PlainTextResponse(generate_latest(), media_type="text/plain; version=0.0.4; charset=utf-8")

    @app.post("/v1/run", response_model=RunResponse, tags=["Orchestrator"], summary="完整编排: Permission→AAIF→Quota→Planning→Execute→Intervention→DataModel")
    async def run(req: RunRequest) -> RunResponse:
        try:
            return await orchestrator.run(req)
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e)) from e
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e)) from e

    @app.post("/v1/permissions/check", tags=["Stable Domain / Permission"], summary="权限 RBAC 检查")
    async def permission_check(req: PermissionCheckReq) -> dict[str, bool]:
        ok = orchestrator.stable.permission.check(req.subject, req.action, req.resource)
        return {"allowed": ok}

    @app.get("/v1/quota/{agent_slug}/status", tags=["Stable Domain / Quota"], summary="查询 Agent 当前配额状态")
    async def quota_status(agent_slug: str) -> dict[str, Any]:
        return await orchestrator.stable.quota.get_status(agent_slug)

    @app.post("/v1/quota/check", tags=["Stable Domain / Quota"], summary="多维度配额预检查 (tokens/daily_calls/concurrency/execution_time)")
    async def quota_check(agent_slug: str, req: QuotaCheckReq) -> dict[str, bool]:
        return await orchestrator.stable.quota.check_multi_dimension(
            agent_slug,
            tokens=req.tokens,
            calls=req.calls,
            duration_s=req.duration_s,
            concurrency=req.concurrency,
        )

    @app.post("/v1/semantic/decompose", tags=["Dynamic Domain / Semantic"], summary="模糊输入→结构化任务分解")
    async def semantic_decompose(req: DecomposeReq) -> list[dict[str, Any]]:
        return await orchestrator.dynamic.semantic.decompose(req.user_input)

    @app.post("/v1/eval", tags=["Dynamic Domain / Intervention"], summary="执行结果评估 (L1规则→L2 LLM→L3人工)")
    async def evaluate(req: EvalReq) -> dict[str, Any]:
        return await orchestrator.dynamic.intervention.evaluate(
            {"query": req.query, "result": req.result}, level=req.level
        )

    @app.post("/v1/data/{ns}", tags=["Stable Domain / DataModel"], summary="DataModel 写入持久化")
    async def data_save(ns: str, req: DataSaveReq) -> dict[str, str]:
        await orchestrator.stable.data_model.save(ns, req.key, req.data)
        return {"status": "saved", "namespace": ns, "key": req.key}

    @app.get("/v1/data/{ns}/{key}", tags=["Stable Domain / DataModel"], summary="DataModel 单键查询")
    async def data_get(ns: str, key: str) -> Any:
        return await orchestrator.stable.data_model.get(ns, key)

    @app.delete("/v1/data/{ns}/{key}", tags=["Stable Domain / DataModel"], summary="DataModel 单键删除")
    async def data_delete(ns: str, key: str) -> dict[str, bool]:
        ok = await orchestrator.stable.data_model.delete(ns, key)
        return {"deleted": ok}

    @app.get("/v1/data/{ns}", tags=["Stable Domain / DataModel"], summary="DataModel 全 namespace 列表")
    async def data_list(ns: str, limit: int = Query(default=50, ge=1, le=500)) -> list[Any]:
        return await orchestrator.stable.data_model.list(ns, limit=limit)

    @app.post("/v1/data/{ns}/query", tags=["Stable Domain / DataModel"], summary="DataModel 条件查询")
    async def data_query(ns: str, req: DataQueryReq) -> list[Any]:
        return await orchestrator.stable.data_model.query(ns, req.filter_expr)

    return app