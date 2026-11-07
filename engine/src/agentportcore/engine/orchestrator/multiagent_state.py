"""多Agent自主规划 — 状态定义 (MessagesState + Annotated reducer).

基于实施方案第五章, OrchestratorState 继承 LangGraph MessagesState,
使用 Annotated reducer 保证 Send fan-out 并发更新安全.

当前 LangGraph 版本 MessagesState 为 TypedDict, 因此 OrchestratorState
同样为 TypedDict (运行时为 dict), 通过 Annotated[type, reducer] 声明
并发安全的状态更新策略. 零自定义消息历史管理代码 (由 MessagesState.messages 内置).
"""
from __future__ import annotations

from typing import Any, Literal, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph import MessagesState
from langgraph.graph.message import add_messages
from typing_extensions import Annotated


def add_to_list(existing: list | None, new: list | None) -> list:
    """列表追加 reducer — 保证 Send fan-out 并发更新不丢失数据."""
    return (existing or []) + (new or [])


def merge_dict(existing: dict | None, new: dict | None) -> dict:
    """字典合并 reducer — 并发 task_results 更新时浅合并, new 覆盖 existing."""
    return {**(existing or {}), **(new or {})}


class OrchestratorState(MessagesState, total=False):
    """多Agent自主规划主状态 — 27业务字段 + MessagesState 内置 messages.

    继承 MessagesState 获得:
      - messages 字段及消息历史自动管理 (追加/截断/trim)
      - conversation_history 由 messages 替代, 零自定义消息历史代码

    Annotated reducer 字段:
      - target_agents / clarification_questions / implicit_constraints: add_to_list
      - task_results: merge_dict
      - completed_tasks / conflict_warnings / plan_hashes / score_history: add_to_list
    保证 Send fan-out 并发状态更新安全, 零自定义锁/并发控制代码.
    """

    query: str
    complexity_level: Literal["L1", "L2", "L3", "L4"]
    subtask_count: int
    needs_parallel: bool
    needs_reflection: bool
    needs_deep_search: bool
    target_agents: Annotated[list[str], add_to_list]
    clarity_level: str
    clarity_score: float
    clarification_questions: Annotated[list[str], add_to_list]
    implicit_constraints: Annotated[list[str], add_to_list]
    plan: dict[str, Any]
    plan_snapshot: dict[str, Any] | None
    task_results: Annotated[dict[str, Any], merge_dict]
    executed_tasks: Annotated[list[str], add_to_list]
    completed_tasks: Annotated[list[str], add_to_list]
    progress_events: Annotated[list[dict[str, Any]], add_to_list]
    iteration: int
    max_iterations: int
    evaluation_score: float
    evaluation_feedback: str
    final_answer: str
    validation_passed: bool
    validation_summary: str
    conflict_warnings: Annotated[list[str], add_to_list]
    plan_hashes: Annotated[list[str], add_to_list]
    score_history: Annotated[list[float], add_to_list]
    config_snapshot: dict[str, Any] | None
    tenant_id: str
    thread_id: str
    token_used: int
    token_budget: int | None


__all__ = ["OrchestratorState", "add_to_list", "merge_dict", "add_messages", "AnyMessage"]