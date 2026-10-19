from agentmesh.engines.langgraph_pg.infrastructure.engine_adapter import LangGraphPgEngineAdapter
from fastapi import APIRouter, HTTPException

router = APIRouter()
_adapter = LangGraphPgEngineAdapter()


@router.get("/health")
async def health():
    try:
        h = await _adapter.health()
        return h.model_dump()
    except Exception as e:
        raise HTTPException(status_code=503, detail=str(e)) from e