from fastapi import APIRouter

from agentmesh.engines.deepagents.infrastructure.engine_adapter import DeepAgentsAdapter
from agentmesh.engines.deepagents.agents.simple.manifest import list_agents

router = APIRouter()


@router.get("/agents")
async def list_agents_endpoint():
    return {"agents": list_agents()}


@router.get("/agents/{agent_slug}")
async def get_agent(agent_slug: str):
    from agentmesh.engines.deepagents.agents.simple.manifest import get_agent_manifest
    manifest = get_agent_manifest(agent_slug)
    if not manifest:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail=f"Agent not found: {agent_slug}")
    return manifest