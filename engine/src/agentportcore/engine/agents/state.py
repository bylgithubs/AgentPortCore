from __future__ import annotations

from operator import add as _list_add
from typing import Annotated, NotRequired, TypedDict

from langchain.agents import AgentState
from langchain_core.messages import AnyMessage
from langgraph.graph import add_messages


def merge_artifacts(existing: list[str] | None, new: list[str] | None) -> list[str]:
    if existing is None:
        return new or []
    if new is None:
        return existing
    return list(dict.fromkeys(existing + new))


def first_str(existing: str | None, new: str | None) -> str:
    if existing:
        return existing
    return new or ""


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

    messages 用 Annotated[list[AnyMessage], add_messages] — LangGraph 内置 reducer,
    Send 并行时自动 merge 多分支 messages, 避免 INVALID_CONCURRENT_GRAPH_UPDATE.
    自定义 list 字段 (completed_agents / subagent_runs / artifacts) 用 operator.add reducer,
    同样 Send 并行自动 merge.
    overwrite 字段 (complexity_level / plan / parallel_group_id / tool_acl) 无 reducer — 后写覆盖前写.
    """
    messages: Annotated[list[AnyMessage], add_messages]
    active_agent: Annotated[str, first_str]
    completed_agents: Annotated[list[str], _list_add]
    subagent_runs: Annotated[list[dict], _list_add]
    artifacts: Annotated[list[str], merge_artifacts]
    complexity_level: NotRequired[str]
    plan: NotRequired[dict]
    parallel_group_id: NotRequired[str]
    tool_acl: NotRequired[dict]
    thread_id: NotRequired[str]