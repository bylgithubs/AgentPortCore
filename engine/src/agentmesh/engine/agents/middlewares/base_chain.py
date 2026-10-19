from __future__ import annotations

from abc import ABC
from typing import Any


class BaseMiddleware(ABC):
    name: str = "base"

    async def before(self, agent_input: dict, context: dict) -> dict:
        return agent_input

    async def after(self, agent_output: dict, context: dict) -> dict:
        return agent_output

    async def intercept_tool_call(self, tool_name: str, tool_args: dict, context: dict) -> tuple[bool, Any]:
        return False, None


class MiddlewareChain:
    def __init__(self) -> None:
        self._middlewares: list[BaseMiddleware] = []

    def add(self, middleware: BaseMiddleware) -> MiddlewareChain:
        self._middlewares.append(middleware)
        return self

    def remove(self, name: str) -> MiddlewareChain:
        self._middlewares = [m for m in self._middlewares if m.name != name]
        return self

    async def run_before(self, agent_input: dict, context: dict) -> dict:
        current = agent_input
        for mw in self._middlewares:
            current = await mw.before(current, context)
        return current

    async def run_after(self, agent_output: dict, context: dict) -> dict:
        current = agent_output
        for mw in reversed(self._middlewares):
            current = await mw.after(current, context)
        return current

    async def run_tool_call(self, tool_name: str, tool_args: dict, context: dict) -> tuple[bool, Any]:
        for mw in self._middlewares:
            intercepted, result = await mw.intercept_tool_call(tool_name, tool_args, context)
            if intercepted:
                return True, result
        return False, None

    def list_names(self) -> list[str]:
        return [m.name for m in self._middlewares]
