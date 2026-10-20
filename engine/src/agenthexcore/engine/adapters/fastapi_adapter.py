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
from pydantic import BaseModel, Field

from agenthexcore.engine.application.engine_orchestrator import (
    EngineOrchestrator,
    RunRequest,
    RunResponse,
)


def create_app() -> FastAPI:
    app = FastAPI(
        title="AgentHexCore Engine API",
        version="2.0.0",
        description="三层六边形架构 — 稳定域 CoreFacade + 动态域 DynamicPortBundle 双核心",
    )
    orchestrator = EngineOrchestrator()

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "architecture": "hexagon-3-layer", "version": "2.0.0"}

    @app.post("/v1/run", response_model=RunResponse)
    async def run(req: RunRequest) -> RunResponse:
        try:
            return await orchestrator.run(req)
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e)) from e
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e)) from e

    class PermissionCheckReq(BaseModel):
        subject: str
        action: str
        resource: str

    @app.post("/v1/permissions/check")
    async def permission_check(req: PermissionCheckReq) -> dict[str, bool]:
        ok = orchestrator.stable.permission.check(req.subject, req.action, req.resource)
        return {"allowed": ok}

    @app.get("/v1/quota/{agent_slug}/status")
    async def quota_status(agent_slug: str) -> dict[str, Any]:
        return await orchestrator.stable.quota.get_status(agent_slug)

    class QuotaCheckReq(BaseModel):
        tokens: int = 0
        calls: int = 1
        duration_s: float = 0.0
        concurrency: int = 1

    @app.post("/v1/quota/check")
    async def quota_check(agent_slug: str, req: QuotaCheckReq) -> dict[str, bool]:
        return await orchestrator.stable.quota.check_multi_dimension(
            agent_slug,
            tokens=req.tokens,
            calls=req.calls,
            duration_s=req.duration_s,
            concurrency=req.concurrency,
        )

    class DecomposeReq(BaseModel):
        user_input: str

    @app.post("/v1/semantic/decompose")
    async def semantic_decompose(req: DecomposeReq) -> list[dict[str, Any]]:
        return await orchestrator.dynamic.semantic.decompose(req.user_input)

    class EvalReq(BaseModel):
        query: str
        result: str
        level: str = Field(default="l1", pattern="^(l1|l2|l3|all)$")

    @app.post("/v1/eval")
    async def evaluate(req: EvalReq) -> dict[str, Any]:
        return await orchestrator.dynamic.intervention.evaluate(
            {"query": req.query, "result": req.result}, level=req.level
        )

    class DataSaveReq(BaseModel):
        key: str
        data: Any

    @app.post("/v1/data/{ns}")
    async def data_save(ns: str, req: DataSaveReq) -> dict[str, str]:
        await orchestrator.stable.data_model.save(ns, req.key, req.data)
        return {"status": "saved", "namespace": ns, "key": req.key}

    @app.get("/v1/data/{ns}/{key}")
    async def data_get(ns: str, key: str) -> Any:
        return await orchestrator.stable.data_model.get(ns, key)

    @app.delete("/v1/data/{ns}/{key}")
    async def data_delete(ns: str, key: str) -> dict[str, bool]:
        ok = await orchestrator.stable.data_model.delete(ns, key)
        return {"deleted": ok}

    @app.get("/v1/data/{ns}")
    async def data_list(ns: str, limit: int = Query(default=50, ge=1, le=500)) -> list[Any]:
        return await orchestrator.stable.data_model.list(ns, limit=limit)

    class DataQueryReq(BaseModel):
        filter_expr: dict[str, Any] | None = None

    @app.post("/v1/data/{ns}/query")
    async def data_query(ns: str, req: DataQueryReq) -> list[Any]:
        return await orchestrator.stable.data_model.query(ns, req.filter_expr)

    return app