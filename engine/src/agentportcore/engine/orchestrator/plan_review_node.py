"""规划阶段方案评审 — 切入点 B.

对 L4 复杂度任务, 在 plan_node 之后、security_gate 之前触发 LLM 批判性评审。
如果评审发现 plan 存在明显缺陷 (依赖不合理/任务遗漏/agent 分配不当),
则返回修改建议并触发重新规划, 避免无效执行。

这是 Bounded Collaboration 在规划阶段的轻量应用:
  proposer = 原规划器产出的 plan
  reviewer = LLM-as-Judge 批判性评审
  共识 = plan 合理性评分 >= 阈值
"""

from __future__ import annotations

import json
from typing import Any

from loguru import logger

_PLAN_REVIEW_THRESHOLD = 6.0


def _should_review(state: dict[str, Any]) -> bool:
    level = state.get("complexity_level", "L1")
    return level == "L4"


async def plan_review_node(state: dict[str, Any], config: Any = None) -> dict[str, Any]:
    """规划评审节点 — 对 L4 计划执行前做 LLM 批判性评审."""
    if not _should_review(state):
        return {"plan_reviewed": True, "plan_review_passed": True}

    plan = state.get("plan", {}) or {}
    tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
    if not tasks:
        return {"plan_reviewed": True, "plan_review_passed": True}

    query = state.get("query", "")
    synthesis_id = plan.get("synthesis_task_id", "")

    tasks_desc = "\n".join(
        f"- {t.get('task_id')} [{t.get('agent_slug')}] deps={t.get('depends_on', [])}: {t.get('description', '')[:150]}"
        for t in tasks if isinstance(t, dict)
    )

    try:
        from agentportcore.engine.planning.llm_gateway import llm_gateway

        llm = llm_gateway.get_chat_model(temperature=0.0)
        prompt = f"""你是多Agent规划评审专家。请批判性评审以下 DAG 任务计划是否合理。

原始问题: {query}

任务计划:
{tasks_desc}
综合任务: {synthesis_id}

评审维度:
1. 任务分解是否完整覆盖问题需求
2. 依赖关系是否合理 (无循环、无冗余)
3. agent 分配是否匹配任务能力需求
4. 综合任务是否能汇总所有前序结果

只输出 JSON:
{{
  "score": 0-10,
  "issues": ["问题1", "问题2"],
  "passed": true/false
}}"""

        resp = await llm.ainvoke(prompt)
        text = getattr(resp, "content", str(resp))
        data = json.loads(text)

        score = float(data.get("score", 0.0))
        passed = bool(data.get("passed", score >= _PLAN_REVIEW_THRESHOLD))
        issues = data.get("issues", [])

        if passed:
            logger.info(f"[plan_review] passed: score={score:.1f}")
            return {
                "plan_reviewed": True,
                "plan_review_passed": True,
                "plan_review_score": score,
            }

        logger.warning(
            f"[plan_review] rejected: score={score:.1f} issues={issues[:3]}"
        )
        return {
            "plan_reviewed": True,
            "plan_review_passed": False,
            "plan_review_score": score,
            "plan_review_issues": issues,
            "needs_replan": True,
            "replan_reason": "plan_review_rejected",
        }

    except Exception as exc:
        logger.warning(f"[plan_review] failed, defaulting to pass: {exc}")
        return {"plan_reviewed": True, "plan_review_passed": True}


__all__ = ["plan_review_node"]