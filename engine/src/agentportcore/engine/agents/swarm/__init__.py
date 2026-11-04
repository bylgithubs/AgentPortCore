"""Swarm execution — now delegates to AgentFactory (实施方案 Step 2).

Old SwarmRouter v1 permanently removed 2026-11-03.
swarm_v20 also removed 2026-11-04 in favor of AgentFactory + deepagents.create_deep_agent.

Entry point:
  from agentportcore.engine.config_loader import AgentFactory
  factory = AgentFactory(config_loader=config_loader)
  graph = await factory.create(complexity="L3", user_input="...")
  result = await graph.ainvoke({"messages": [...]})
"""
from __future__ import annotations


def __getattr__(name: str):
    if name in ("SwarmRouter", "create_handoff_tool", "swarm_router"):
        raise AttributeError(
            f"[DEPRECATED] {name} is removed. "
            "Use agentportcore.engine.config_loader.AgentFactory instead."
        )
    raise AttributeError(f"module 'agentportcore.engine.agents.swarm' has no attribute {name}")