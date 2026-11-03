from __future__ import annotations

from operator import add as _list_add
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


class SwarmState(TypedDict, total=False):
    """LangGraph Command.PARENT 官方 Handoff 编排专用 State schema.

    继承 langgraph_swarm.SwarmState 的 messages + active_agent 基础字段,
    追加自定义 list reducer 字段 (completed_agents / subagent_runs / artifacts),
    overwrite 字段 (complexity_level / plan / parallel_group_id / tool_acl).

    list reducer 用 Annotated[list, operator.add] — Send 并行时自动 merge;
    overwrite 字段不指定 reducer — 后写覆盖前写.
    """
    messages: list
    active_agent: NotRequired[str]
    completed_agents: Annotated[list[str], _list_add]
    subagent_runs: Annotated[list[dict], _list_add]
    artifacts: Annotated[list[str], merge_artifacts]
    complexity_level: NotRequired[str]
    plan: NotRequired[dict]
    parallel_group_id: NotRequired[str]
    tool_acl: NotRequired[dict]
    thread_id: NotRequired[str]