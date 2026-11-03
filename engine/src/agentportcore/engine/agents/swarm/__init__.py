"""[DEPRECATED 2026-11-03] Old SwarmRouter v1 package — permanently removed.

All swarm execution now goes through swarm_v20:
  New: agentportcore.engine.agents.swarm_v20.swarm.build_swarm_graph()
  New: agentportcore.engine.agents.swarm_v20.remote_handoff (Federation)
  New: SwarmV20Agent (LangGraph Send parallel + Command.PARENT)

Direct import of this package does NOT raise (allows pkgutil.walk_packages to traverse),
but accessing SwarmRouter or swarm_router raises NotImplementedError.
"""
from __future__ import annotations


class _DEPRECATED_SWARM_ROUTER:
    def __init__(self):
        raise NotImplementedError(
            "[DEPRECATED 2026-11-03] Old SwarmRouter v1 is permanently removed. "
            "Use agentportcore.engine.agents.swarm_v20.swarm.build_swarm_graph() instead."
        )


class SwarmRouter(_DEPRECATED_SWARM_ROUTER):
    pass


def create_handoff_tool(*args, **kwargs):
    raise NotImplementedError(
        "[DEPRECATED 2026-11-03] Old create_handoff_tool is removed. "
        "Use langgraph_swarm.create_handoff_tool() from swarm_v20 agents."
    )


swarm_router = None


__all__ = ["SwarmRouter", "create_handoff_tool", "swarm_router"]