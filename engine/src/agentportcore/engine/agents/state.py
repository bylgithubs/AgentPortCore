from __future__ import annotations

from operator import add as _list_add
from typing import Annotated, NotRequired, TypedDict

from langchain.agents import AgentState
from langchain_core.messages import AnyMessage
from langgraph.channels import DeltaChannel
from langgraph.graph import add_messages
from langgraph.pregel._messages import _messages_delta_reducer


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
    artifacts: Annotated[list[str], DeltaChannel(reducer=merge_artifacts, snapshot_frequency=2000)]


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
    """LangGraph Command.PARENT 官方 Handoff 编排专用 State schema + DeltaChannel.

    messages / completed_agents / subagent_runs / artifacts 四个增量写入字段
    用 DeltaChannel(reducer=..., snapshot_frequency=2000) — 相比默认 TopicChannel
    每 2000 次更新才生成一次快照, checkpoint 体积显著减小, 适合 Send 并行多分支 merge 场景.

    overwrite 字段 (complexity_level / plan / parallel_group_id / tool_acl) 无 reducer — 后写覆盖前写.
    """
    messages: Annotated[list[AnyMessage], DeltaChannel(reducer=_messages_delta_reducer, snapshot_frequency=1000)]
    active_agent: Annotated[str, first_str]
    completed_agents: Annotated[list[str], DeltaChannel(reducer=_list_add, snapshot_frequency=2000)]
    subagent_runs: Annotated[list[dict], DeltaChannel(reducer=_list_add, snapshot_frequency=2000)]
    artifacts: Annotated[list[str], DeltaChannel(reducer=merge_artifacts, snapshot_frequency=2000)]
    complexity_level: NotRequired[str]
    plan: NotRequired[dict]
    parallel_group_id: NotRequired[str]
    tool_acl: NotRequired[dict]
    thread_id: NotRequired[str]
