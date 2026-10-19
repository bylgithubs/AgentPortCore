from __future__ import annotations

from typing import Annotated, NotRequired, TypedDict

from langchain.agents import AgentState


def merge_artifacts(existing: list[str] | None, new: list[str] | None) -> list[str]:
    if existing is None:
        return new or []
    if new is None:
        return existing
    return list(dict.fromkeys(existing + new))


class BaseState(AgentState):
    artifacts: Annotated[list[str], merge_artifacts]


class ComplexityAwareState(BaseState):
    complexity_level: NotRequired[str]
    plan: NotRequired[dict]
    subagent_results: NotRequired[list[dict]]
    token_usage: NotRequired[dict]


class AgentStatePayload(TypedDict, total=False):
    todos: list
    files: dict
    artifacts: list[str]
    subagent_runs: list[dict]
    token_usage: dict | None
    complexity_level: str
    plan: dict
