from __future__ import annotations

from loguru import logger


async def register_builtin_tools() -> None:
    from agentportcore.engine.interfaces.tool_registry import tool_registry
    from agentportcore.engine.server.schemas import RegisteredTool

    tool_registry.register(
        RegisteredTool(
            tool_id="sandbox_execute",
            source="builtin",
            tool_schema={
                "type": "object",
                "properties": {"command": {"type": "string"}, "timeout": {"type": "integer"}},
            },
            capabilities=["code_execution", "shell"],
        )
    )
    tool_registry.register(
        RegisteredTool(
            tool_id="kb_search",
            source="builtin",
            tool_schema={
                "type": "object",
                "properties": {"query": {"type": "string"}, "kb_id": {"type": "string"}, "top_k": {"type": "integer"}},
            },
            capabilities=["knowledge_retrieval", "rag"],
        )
    )
    tool_registry.register(
        RegisteredTool(
            tool_id="graph_query",
            source="builtin",
            tool_schema={"type": "object", "properties": {"query": {"type": "string"}, "depth": {"type": "integer"}}},
            capabilities=["knowledge_graph", "entity_lookup"],
        )
    )
    logger.info("ToolRegistry: builtin tools registered")


async def register_all_tools() -> None:
    await register_builtin_tools()
    try:
        from agentportcore.engine.infrastructure.multimodal.tools import register_multimodal_tools

        await register_multimodal_tools()
    except Exception as exc:
        logger.warning(f"register_multimodal_tools skipped: {exc}")
