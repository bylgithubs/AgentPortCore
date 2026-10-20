from __future__ import annotations

from typing import Any

from agenthexcore.engine.agents.middlewares.base_chain import BaseMiddleware
from loguru import logger


class MemoryMiddleware(BaseMiddleware):
    name = "memory"

    async def before(self, agent_input: dict, context: dict) -> dict:
        from agenthexcore.engine.agents.memory.procedural_store import procedural_store
        from agenthexcore.engine.agents.memory.semantic_store import semantic_store

        messages = agent_input.get("messages", [])
        if not messages:
            return agent_input

        last_human = None
        for msg in reversed(messages):
            if getattr(msg, "type", "") == "human":
                last_human = getattr(msg, "content", "") if hasattr(msg, "content") else msg.get("content", "")
                break

        if last_human:
            try:
                sem_memories = await semantic_store.retrieve(last_human, top_k=3)
                proc_memories = await procedural_store.retrieve(last_human, top_k=2)

                semantic_text = "\n".join(f"- {m.content}" for m in sem_memories)
                procedural_text = "\n".join(f"- {m.content}" for m in proc_memories)

                if semantic_text or procedural_text:
                    from langchain_core.messages import SystemMessage

                    mem_block = ""
                    if semantic_text:
                        mem_block += f"\n[Semantic Memory]\n{semantic_text}\n"
                    if procedural_text:
                        mem_block += f"\n[Procedural Memory]\n{procedural_text}\n"

                    existing_sys = None
                    for m in messages:
                        if getattr(m, "type", "") == "system":
                            existing_sys = m
                            break
                    if existing_sys is None:
                        messages.insert(0, SystemMessage(content=mem_block))
                    else:
                        existing_sys.content = (existing_sys.content or "") + mem_block
            except Exception as exc:
                logger.debug(f"memory retrieval skipped: {exc}")

        agent_input["messages"] = messages
        return agent_input


class SummaryMiddleware(BaseMiddleware):
    name = "summary"

    def __init__(self, run_context: dict | None = None) -> None:
        self.run_context = run_context or {}

    async def after(self, agent_output: dict, context: dict) -> dict:
        from agenthexcore.engine.domain.services.blackboard import get_blackboard

        try:
            run_id = self.run_context.get("run_id") or context.get("run_id")
            if run_id:
                bb = get_blackboard(run_id)
                messages = agent_output.get("messages", [])
                if messages:
                    last_content = getattr(messages[-1], "content", str(messages[-1]))[:200]
                    bb.write("last_agent_output", last_content)
        except Exception:
            pass
        return agent_output


class TokenUsageMiddleware(BaseMiddleware):
    name = "token_usage"

    def __init__(self, budget: int | None = None) -> None:
        self.budget = budget
        self._usage: dict[str, int] = {"input": 0, "output": 0, "total": 0}

    async def before(self, agent_input: dict, context: dict) -> dict:
        messages = agent_input.get("messages", [])
        estimated = sum(len(str(m)) // 4 for m in messages)
        self._usage["input"] += estimated
        if self.budget and self._usage["total"] > self.budget:
            logger.warning(f"token budget exceeded: {self._usage['total']}/{self.budget}")
        return agent_input

    async def after(self, agent_output: dict, context: dict) -> dict:
        messages = agent_output.get("messages", [])
        estimated = sum(len(str(m)) // 4 for m in messages)
        self._usage["output"] += estimated
        self._usage["total"] += estimated
        return agent_output

    def usage(self) -> dict[str, int]:
        return dict(self._usage)


class SteerMiddleware(BaseMiddleware):
    name = "steer"

    def __init__(self, goal: str = "", max_iterations: int = 10) -> None:
        self.goal = goal
        self.max_iterations = max_iterations
        self._iteration = 0

    async def after(self, agent_output: dict, context: dict) -> dict:
        self._iteration += 1
        if self._iteration > self.max_iterations:
            logger.warning(f"agent exceeded max iterations ({self.max_iterations})")
        return agent_output


class DynamicToolMiddleware(BaseMiddleware):
    name = "dynamic_tool"

    async def intercept_tool_call(self, tool_name: str, tool_args: dict, context: dict) -> tuple[bool, Any]:
        from agenthexcore.engine.interfaces.tool_registry import tool_registry

        if tool_registry.get(tool_name) is not None:
            return False, None
        return False, None


class ModelInputMiddleware(BaseMiddleware):
    name = "model_input"

    def __init__(self, template_vars: dict[str, Any] | None = None) -> None:
        self.template_vars = template_vars or {}

    async def before(self, agent_input: dict, context: dict) -> dict:
        messages = agent_input.get("messages", [])
        for m in messages:
            if hasattr(m, "content") and isinstance(m.content, str):
                for key, val in self.template_vars.items():
                    m.content = m.content.replace(f"{{{{{key}}}}}", str(val))
        return agent_input


class SubagentTaskMiddleware(BaseMiddleware):
    name = "subagent_task"

    async def intercept_tool_call(self, tool_name: str, tool_args: dict, context: dict) -> tuple[bool, Any]:
        if tool_name.startswith("subagent_") or tool_args.get("delegate_to"):
            logger.debug(f"subagent delegation detected: {tool_name}")
        return False, None


class ContextWindowMiddleware(BaseMiddleware):
    name = "context_window"

    def __init__(
        self,
        max_messages: int = 12,
        rolling_window: int = 6,
        enable_importance_filter: bool = True,
    ) -> None:
        self.max_messages = max_messages
        self.rolling_window = rolling_window
        self.enable_importance_filter = enable_importance_filter
        self._important_markers = frozenset(
            [
                "SYSTEM:",
                "ignore previous",
                "ALWAYS",
                "NEVER",
                "CRITICAL",
                "IMPORTANT",
                "REQUIRED",
                "MUST",
                "必须",
                "重要",
                "关键",
            ]
        )

    async def before(self, agent_input: dict, context: dict) -> dict:
        messages = agent_input.get("messages", [])
        if len(messages) <= self.max_messages:
            return agent_input

        system_msgs = [m for m in messages if getattr(m, "type", "") == "system"]
        recent = messages[-self.rolling_window :]
        important = []
        if self.enable_importance_filter:
            for m in messages[: -self.rolling_window]:
                content = getattr(m, "content", str(m))
                if any(marker.lower() in content.lower() for marker in self._important_markers):
                    important.append(m)

        kept = system_msgs + important + recent
        agent_input["messages"] = kept
        logger.debug(f"context window: trimmed {len(messages)} → {len(kept)} (important={len(important)})")
        return agent_input
