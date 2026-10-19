from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from loguru import logger

from agentmesh.engine.config.settings import get_settings
from agentmesh.engine.domain.entities.toolbox import AuthType, McpTool, RateLimit, Toolbox, ToolboxRegistry
from agentmesh.engine.infrastructure.observability.metrics import metrics
from agentmesh.engine.interfaces.tool_registry import tool_registry
from agentmesh.engine.server.routers._shared import _err
from agentmesh.engine.server.schemas import (
    GraphIngestRequest,
    GraphIngestResponse,
    GraphQueryRequest,
    GraphQueryResponse,
    GraphTraverseRequest,
    GraphTraverseResponse,
    KnowledgeAddRequest,
    KnowledgeAddResponse,
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
    ToolboxCreateRequest,
    ToolboxCreateResponse,
    ToolboxDetailResponse,
    ToolboxListResponse,
    ToolboxVersionsResponse,
    ToolRegisterRequest,
    ToolRegisterResponse,
    ToolsListResponse,
)
from agentmesh.engine.server.schemas.protocol_schemas import McpToolSchema

router = APIRouter(tags=["tools"])
_toolbox_registry = ToolboxRegistry()


@router.post("/kb/{kb_id}/search", response_model=KnowledgeSearchResponse)
async def search_knowledge_base(kb_id: str, req: KnowledgeSearchRequest) -> KnowledgeSearchResponse:
    from agentmesh.engine.infrastructure.knowledge.adapter import get_knowledge_base_adapter

    adapter = get_knowledge_base_adapter()
    results = await adapter.search(
        kb_ids=[kb_id],
        query=req.query,
        uid=req.uid,
        top_k=req.top_k,
    )
    return KnowledgeSearchResponse(
        kb_id=kb_id,
        query=req.query,
        results=[
            {
                "chunk_id": r.chunk_id,
                "content": r.content[:500],
                "score": r.final_score or r.rrf_score or 0.0,
                "source": r.source,
                "metadata": r.metadata or {},
            }
            for r in results
        ],
    )


@router.post("/kb/add", response_model=KnowledgeAddResponse)
async def add_knowledge_chunks(req: KnowledgeAddRequest) -> KnowledgeAddResponse:
    from agentmesh.engine.domain.ports.knowledge_base import ChunkInput
    from agentmesh.engine.infrastructure.knowledge.adapter import get_knowledge_base_adapter

    adapter = get_knowledge_base_adapter()
    chunk_inputs = [
        ChunkInput(content=c["content"], metadata=c.get("metadata", {}))
        for c in req.chunks
    ]
    await adapter.add_chunks(req.kb_id, chunk_inputs, uid=req.uid)
    metrics.incr("kb_chunks_added")
    return KnowledgeAddResponse(kb_id=req.kb_id, added=len(req.chunks))


@router.post("/graph/query", response_model=GraphQueryResponse)
async def query_knowledge_graph(req: GraphQueryRequest) -> GraphQueryResponse:
    from agentmesh.engine.infrastructure.knowledge.graph.retriever import query_subgraph

    result = await query_subgraph(uid=req.uid, entity_name=req.query, depth=2)
    return GraphQueryResponse(
        entities=result.get("entities", []),
        relations=result.get("relations", []),
    )


@router.post("/graph/traverse", response_model=GraphTraverseResponse)
async def traverse_graph(req: GraphTraverseRequest) -> GraphTraverseResponse:
    from agentmesh.engine.infrastructure.knowledge.graph.retriever import traverse_recursive

    result = await traverse_recursive(
        uid=req.uid, start_id=req.start_id, direction=req.direction, max_depth=req.max_depth
    )
    return GraphTraverseResponse(
        entities=result.get("entities", []),
        relations=result.get("relations", []),
        start_id=req.start_id,
    )


@router.post("/graph/ingest", response_model=GraphIngestResponse)
async def ingest_graph(req: GraphIngestRequest) -> GraphIngestResponse:
    from agentmesh.engine.infrastructure.knowledge.graph.retriever import ingest_graph

    await ingest_graph(uid=req.uid, entities=req.entities, relations=req.relations)
    metrics.incr("graph_ingest", labels={"entities": str(len(req.entities)), "relations": str(len(req.relations))})
    return GraphIngestResponse(entities=len(req.entities), relations=len(req.relations))


@router.get("/tools", response_model=ToolsListResponse)
async def list_tools() -> ToolsListResponse:
    return ToolsListResponse(tools=tool_registry.list_all())


@router.post("/tools/register", response_model=ToolRegisterResponse)
async def register_tool(req: ToolRegisterRequest) -> ToolRegisterResponse:
    from agentmesh.engine.server.schemas import RegisteredTool

    tool_registry.register(
        RegisteredTool(
            tool_id=req.tool_id,
            source=req.source,
            mcp_endpoint=req.mcp_endpoint,
            schema=req.tool_schema,
            requires_auth=req.requires_auth,
            capabilities=req.capabilities,
        )
    )
    metrics.incr("tool_registrations")
    return ToolRegisterResponse(tool_id=req.tool_id, registered=True)


@router.delete("/tools/register/{tool_id}")
async def unregister_tool(tool_id: str):
    ok = tool_registry.unregister(tool_id)
    if not ok:
        return _err("TOOL_NOT_FOUND", f"tool {tool_id} not found", status=404)
    return {"unregistered": True}


@router.post("/toolboxes", response_model=ToolboxCreateResponse)
async def create_toolbox(req: ToolboxCreateRequest) -> ToolboxCreateResponse:
    tb = Toolbox(
        toolbox_id=req.toolbox_id,
        version=req.version,
        description=req.description,
        auth_type=AuthType(req.auth_type),
        auth_env_var=req.auth_env_var,
        rate_limit=RateLimit(
            requests_per_minute=req.rate_limit.requests_per_minute, burst_multiplier=req.rate_limit.burst_multiplier
        ),
        mcp_endpoint=req.mcp_endpoint,
        mcp_transport=req.mcp_transport,
        healthcheck_url=req.healthcheck_url,
        owner=req.owner,
        metadata=req.metadata,
        tools=[
            McpTool(
                tool_id=t.tool_id,
                description=t.description,
                input_schema=t.input_schema,
                output_schema=t.output_schema,
                tags=t.tags,
            )
            for t in req.tools
        ],
    )
    _toolbox_registry.register(tb)
    metrics.incr("toolbox_registrations")
    return ToolboxCreateResponse(toolbox_id=req.toolbox_id, version=req.version, registered=True)


@router.get("/toolboxes", response_model=ToolboxListResponse)
async def list_toolboxes() -> ToolboxListResponse:
    items = []
    for tb in _toolbox_registry.list_all():
        items.append(
            {
                "toolbox_id": tb.toolbox_id,
                "version": tb.version,
                "description": tb.description,
                "auth_type": tb.auth_type.value,
                "tool_count": tb.tool_count,
                "is_remote": tb.is_remote,
                "owner": tb.owner,
            }
        )
    return ToolboxListResponse(toolboxes=items)


@router.get("/toolboxes/{toolbox_id}", response_model=ToolboxDetailResponse)
async def get_toolbox(toolbox_id: str, version: str | None = None) -> ToolboxDetailResponse:
    tb = _toolbox_registry.get(toolbox_id, version)
    if tb is None:
        raise HTTPException(status_code=404, detail=f"toolbox {toolbox_id} not found")
    return ToolboxDetailResponse(
        toolbox_id=tb.toolbox_id,
        version=tb.version,
        description=tb.description,
        auth_type=tb.auth_type.value,
        tool_count=tb.tool_count,
        is_remote=tb.is_remote,
        mcp_endpoint=tb.mcp_endpoint,
        healthcheck_url=tb.healthcheck_url,
        tools=[
            McpToolSchema(
                tool_id=t.tool_id,
                description=t.description,
                input_schema=t.input_schema,
                output_schema=t.output_schema,
                tags=t.tags,
            )
            for t in tb.tools
        ],
    )


@router.get("/toolboxes/{toolbox_id}/versions", response_model=ToolboxVersionsResponse)
async def list_toolbox_versions(toolbox_id: str) -> ToolboxVersionsResponse:
    versions = _toolbox_registry.list_versions(toolbox_id)
    if not versions:
        raise HTTPException(status_code=404, detail=f"toolbox {toolbox_id} not found")
    return ToolboxVersionsResponse(toolbox_id=toolbox_id, versions=versions)


@router.delete("/toolboxes/{toolbox_id}")
async def delete_toolbox(toolbox_id: str, version: str | None = None):
    ok = _toolbox_registry.remove(toolbox_id, version)
    if not ok:
        raise HTTPException(status_code=404, detail=f"toolbox {toolbox_id} not found")
    return JSONResponse(content={"deleted": True})


# ═══════════════════════════════════════════════════════════
# v1.1.0 新增：Bounded Collaboration 受限协作端点
# ═══════════════════════════════════════════════════════════

from agentmesh.engine.domain.services.bounded_collaboration import (
    BoundedCollaborationOrchestrator,
)

_collaborations: dict[str, BoundedCollaborationOrchestrator] = {}