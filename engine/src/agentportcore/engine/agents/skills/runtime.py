from __future__ import annotations

from typing import Any

from agentportcore.engine.agents.skills.base import skill_registry
from agentportcore.engine.domain.value_objects.tool_security_gateway import ToolSecurityGateway
from loguru import logger


def register_skill_tools_to_gateway() -> int:
    gateway = ToolSecurityGateway()
    count = 0
    for reg in skill_registry.get_all_registrations():
        for tool in reg.manifest.tools:
            tool_id = tool.get("name", tool.get("tool_id", ""))
            if tool_id:
                gateway.allow(tool_id, source=f"skill:{reg.manifest.skill_id}")
                count += 1
    return count


async def invoke_skill_tool(
    skill_id: str,
    tool_name: str,
    tool_args: dict[str, Any],
    run_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from agentportcore.engine.agents.skills.approval import tool_approval_service

    reg = skill_registry.get(skill_id)
    if reg is None:
        return {"error": f"skill {skill_id} not found"}

    gateway = ToolSecurityGateway()
    decision = gateway.evaluate(tool_name, tool_args)
    if decision == ToolSecurityGateway.DENY:
        return {"error": f"tool {tool_name} denied by security gateway"}
    if decision == ToolSecurityGateway.REQUIRE_APPROVAL:
        run_id = (run_context or {}).get("run_id", "unknown")
        req = await tool_approval_service.request_approval(run_id, tool_name, tool_args, skill_id=skill_id)
        return {"approval_pending": True, "request_id": req.request_id, "tool": tool_name}

    if reg.handler is not None:
        try:
            result = await reg.handler(**tool_args) if _iscoro(reg.handler) else reg.handler(**tool_args)
            return {"result": result, "skill": skill_id, "tool": tool_name}
        except Exception as exc:
            logger.error(f"skill tool execution failed: {skill_id}.{tool_name}: {exc}")
            return {"error": str(exc)}
    return {"error": f"skill {skill_id} has no handler registered for tool {tool_name}"}


def _iscoro(func: Any) -> bool:
    import asyncio

    return inspect.iscoroutinefunction(func)
