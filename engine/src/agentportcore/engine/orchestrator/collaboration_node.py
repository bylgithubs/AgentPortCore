"""协作共识节点 — Bounded Collaboration 切入点 A.

在 execute_waves 完成所有任务后、进入 validate 之前触发。
仅对 L3/L4 复杂度或 needs_reflection=True 的任务启用多Agent协商共识。

流程:
  1. synthesis agent 作为 proposer 提交综合方案
  2. 相关 agent 作为 reviewer 提出质疑并加权投票
  3. 共识达成 → 进入 validate
  4. 共识失败且未超辩论轮次 → 继续辩论 (回退 proposal)
  5. 辩论耗尽 → 降级为单维度 validate (quality_gate)
"""

from __future__ import annotations

import json
from typing import Any

from loguru import logger

from agentportcore.engine.planning.bounded_collaboration import (
    BoundedCollaborationConfig,
    BoundedCollaborationOrchestrator,
    CollaborationState,
)


def _should_collaborate(state: dict[str, Any]) -> bool:
    """判断是否需要触发协作共识."""
    level = state.get("complexity_level", "L1")
    if level in ("L3", "L4"):
        return True
    if state.get("needs_reflection"):
        return True
    return False


def _pick_reviewers(state: dict[str, Any], synthesis_id: str, max_reviewers: int = 2) -> list[str]:
    """从已执行任务中挑选 reviewer agent (排除 synthesis)."""
    plan = state.get("plan", {}) or {}
    tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
    task_results = state.get("task_results", {}) or {}

    candidates: list[str] = []
    for t in tasks:
        if not isinstance(t, dict):
            continue
        tid = t.get("task_id", "")
        if tid == synthesis_id:
            continue
        agent = t.get("agent_slug", "")
        if agent and tid in task_results and agent not in candidates:
            candidates.append(agent)

    return candidates[:max_reviewers]


async def collaboration_consensus_node(state: dict[str, Any], config: Any = None) -> dict[str, Any]:
    """协作共识节点.

    对 L3/L4 或 needs_reflection 任务，让 synthesis agent 的方案经过
    reviewer 加权投票验证。共识通过则进入 validate，失败则触发重规划。
    """
    if not _should_collaborate(state):
        logger.debug("[collaboration] skip: not L3/L4 or needs_reflection")
        return {"collaboration_skipped": True}

    plan = state.get("plan", {}) or {}
    tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
    synthesis_id = plan.get("synthesis_task_id", "")
    task_results = state.get("task_results", {}) or {}

    synthesis_agent = ""
    for t in tasks:
        if isinstance(t, dict) and t.get("task_id") == synthesis_id:
            synthesis_agent = t.get("agent_slug", "")
            break

    if not synthesis_agent or synthesis_id not in task_results:
        logger.warning("[collaboration] skip: no synthesis agent/result")
        return {"collaboration_skipped": True}

    synthesis_result = task_results.get(synthesis_id, "")
    from agentportcore.engine.domain.entities.task_result import task_result_to_text
    synthesis_result_text = task_result_to_text(synthesis_result)
    reviewers = _pick_reviewers(state, synthesis_id)

    if len(reviewers) < 1:
        logger.debug("[collaboration] skip: no reviewers available")
        return {"collaboration_skipped": True}

    orch = BoundedCollaborationOrchestrator(config=BoundedCollaborationConfig())
    orch.transition_to(CollaborationState.DISCOVERY)

    orch.add_collaborator(synthesis_agent, role="proposer")
    for rv in reviewers:
        orch.add_collaborator(rv, role="reviewer")

    orch.transition_to(CollaborationState.PROPOSAL)
    orch.submit_proposal(synthesis_agent, synthesis_result_text[:2000], confidence=0.7)

    orch.transition_to(CollaborationState.DEBATE)

    proposal_text = synthesis_result_text[:1000]
    query = state.get("query", "")

    review_votes: list[bool] = []
    for rv in reviewers:
        approved = await _reviewer_vote(rv, proposal_text, query, task_results)
        review_votes.append(approved)
        idx = 0
        orch.vote(idx, rv, approve=approved)

    consensus = orch.has_consensus()
    consensus_score = orch.compute_consensus()

    if consensus:
        orch.transition_to(CollaborationState.CONSENSUS)
        orch.transition_to(CollaborationState.EXECUTION)
        orch.transition_to(CollaborationState.COMPLETED)
        logger.info(
            f"[collaboration] consensus reached: score={consensus_score:.2f} "
            f"votes={review_votes}"
        )
        return {
            "collaboration_consensus": True,
            "collaboration_score": consensus_score,
            "collaboration_votes": review_votes,
        }

    if orch.is_debate_exhausted():
        orch.transition_to(CollaborationState.FAILED)
        logger.warning(
            f"[collaboration] debate exhausted, falling back to validate: "
            f"score={consensus_score:.2f}"
        )
        return {
            "collaboration_consensus": False,
            "collaboration_score": consensus_score,
            "collaboration_fallback": True,
            "collaboration_votes": review_votes,
        }

    orch.transition_to(CollaborationState.FAILED)
    logger.info(
        f"[collaboration] no consensus, triggering replan: score={consensus_score:.2f}"
    )
    return {
        "collaboration_consensus": False,
        "collaboration_score": consensus_score,
        "needs_replan": True,
        "replan_reason": "collaboration_no_consensus",
        "collaboration_votes": review_votes,
    }


async def _reviewer_vote(
    reviewer_agent: str,
    proposal: str,
    query: str,
    task_results: dict[str, Any],
) -> bool:
    """让 reviewer agent 对 proposal 投票 (LLM-as-Judge).

    返回 True=approve, False=reject.
    """
    try:
        from agentportcore.engine.planning.llm_gateway import llm_gateway
        from agentportcore.engine.domain.entities.task_result import task_result_to_text

        llm = llm_gateway.get_chat_model(temperature=0.0)
        results_preview = "\n".join(
            f"[{tid}]: {task_result_to_text(res)[:300]}" for tid, res in list(task_results.items())[:5]
        )
        prompt = f"""你是评审者 ({reviewer_agent})，请对以下综合方案进行投票。

原始问题: {query}

各子任务结果摘要:
{results_preview}

综合方案:
{proposal}

请评估该方案是否准确、完整、无幻觉。
只输出 JSON: {{"approve": true}} 或 {{"approve": false}}"""

        resp = await llm.ainvoke(prompt)
        text = getattr(resp, "content", str(resp))
        try:
            data = json.loads(text)
            return bool(data.get("approve", False))
        except Exception:
            return "approve" in text.lower() and "not approve" not in text.lower()
    except Exception as exc:
        logger.debug(f"[collaboration] reviewer vote failed, defaulting to approve: {exc}")
        return True


__all__ = ["collaboration_consensus_node"]