from fastapi import APIRouter

from agentmesh.engines.deepagents.infrastructure.engine_adapter import DeepAgentsAdapter

router = APIRouter()
_adapter = DeepAgentsAdapter()


@router.get("/health")
async def health():
    h = await _adapter.health()
    return h.model_dump()