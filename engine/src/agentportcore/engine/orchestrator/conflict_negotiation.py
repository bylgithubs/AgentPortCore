"""资源冲突协商 — 切入点 C.

替代单纯的强制串行化: 当 detect_resource_conflicts 检测到冲突时,
先让冲突涉及的 agent 通过 LLM 协商解决 (调整资源分配/拆分/重排),
协商失败再降级为 _serialize_conflicting_tasks 强制串行.
"""

from __future__ import annotations

import json
from typing import Any

from loguru import logger


async def negotiate_conflicts(
    plan: dict[str, Any],
    conflicts: list[dict[str, Any]],
    query: str = "",
) -> tuple[dict[str, Any], bool]:
    """尝试通过 LLM 协商解决资源冲突.

    Args:
        plan: 任务计划 dict
        conflicts: detect_resource_conflicts 返回的冲突列表
        query: 原始问题

    Returns:
        (modified_plan, negotiated): 协商后的计划 + 是否协商成功
        协商失败时返回原 plan (调用方应降级为强制串行)
    """
    if not conflicts:
        return plan, True

    task_map = {t["task_id"]: t for t in plan.get("tasks", []) if isinstance(t, dict)}
    involved_agents: set[str] = set()
    for c in conflicts:
        for key in ("task_a", "task_b"):
            tid = c.get(key, "")
            t = task_map.get(tid)
            if t and t.get("agent_slug"):
                involved_agents.add(t["agent_slug"])

    if len(involved_agents) < 2:
        logger.debug("[conflict_negotiation] < 2 agents involved, skip negotiation")
        return plan, False

    conflict_summary = "\n".join(
        f"- {c.get('task_a')} vs {c.get('task_b')} on {c.get('resource')} ({c.get('type', 'conflict')})"
        for c in conflicts
    )
    tasks_summary = "\n".join(
        f"- {t.get('task_id')} [{t.get('agent_slug')}]: {t.get('description', '')[:120]}"
        for t in plan.get("tasks", []) if isinstance(t, dict)
    )

    try:
        from agentportcore.engine.planning.llm_gateway import llm_gateway

        llm = llm_gateway.get_chat_model(temperature=0.0)
        prompt = f"""你是多Agent资源冲突调解器。以下任务计划存在资源冲突，请重新分配依赖关系以解决冲突（优先保留并行可能，仅在必要时串行化）。

原始问题: {query[:300]}

任务列表:
{tasks_summary}

冲突:
{conflict_summary}

请输出调整后的 depends_on 关系，只输出 JSON:
{{
  "adjustments": [
    {{"task_id": "t1", "depends_on": ["t2"]}},
    ...
  ],
  "negotiated": true
}}

如果无法通过调整依赖解决，返回 {{"negotiated": false}}"""

        resp = await llm.ainvoke(prompt)
        text = getattr(resp, "content", str(resp))
        data = json.loads(text)

        if not data.get("negotiated", False):
            logger.info("[conflict_negotiation] LLM reports unresolvable, falling back to serialize")
            return plan, False

        adjustments = data.get("adjustments", [])
        if not isinstance(adjustments, list):
            return plan, False

        applied = 0
        for adj in adjustments:
            if not isinstance(adj, dict):
                continue
            tid = adj.get("task_id", "")
            new_deps = adj.get("depends_on", [])
            if tid in task_map and isinstance(new_deps, list):
                task_map[tid]["depends_on"] = new_deps
                applied += 1

        if applied == 0:
            return plan, False

        logger.info(f"[conflict_negotiation] resolved {applied} task dependencies via negotiation")
        return plan, True

    except Exception as exc:
        logger.warning(f"[conflict_negotiation] failed, falling back to serialize: {exc}")
        return plan, False


__all__ = ["negotiate_conflicts"]
