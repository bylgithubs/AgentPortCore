from agentmesh.engines.langgraph_pg.application.deps import get_agent_registry
from fastapi import APIRouter, HTTPException

router = APIRouter()


@router.get("/agents")
async def list_agents(limit: int = 100):
    registry = get_agent_registry()
    agents = await registry.list(limit)
    return {"agents": agents}


@router.get("/agents/{agent_slug}")
async def get_agent(agent_slug: str):
    registry = get_agent_registry()
    agent = await registry.get(agent_slug)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent
