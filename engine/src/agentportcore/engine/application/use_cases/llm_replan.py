"""LLM 动态 DAG 重规划

当 DAG 执行过程中某个节点失败时，利用 LLM 重新规划剩余任务：
- 分析失败原因 + 已完成节点的结果
- 生成新的 DAG 计划（可以替换 Agent、移除节点、调整依赖）
- 合并已完成节点 + 新计划 → 继续执行

这是 AgentPortCore 的核心提升：失败了可以自动 LLM 重规划并继续执行，而非只能手动重试。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from loguru import logger


@dataclass
class ReplanResult:
    success: bool
    new_nodes: list[dict[str, Any]]
    new_waves: list[list[str]]
    reason: str = ""


def build_replan_prompt(
    *,
    original_nodes: list[dict[str, Any]],
    completed_results: dict[str, Any],
    failed_node_id: str,
    failed_error: str,
    failed_node_agent: str = "",
    available_agents: list[str] | None = None,
    memory_context: str = "",
) -> str:
    """构建 LLM 重规划提示"""
    completed_summary = []
    from agentportcore.engine.domain.entities.task_result import task_result_to_text
    for nid, result in completed_results.items():
        content = task_result_to_text(result)[:300] if result else "(无输出)"
        completed_summary.append(f"  - {nid}: {content}")

    original_summary = []
    for n in original_nodes:
        status = (
            "✅已完成"
            if n.get("node_id") in completed_results
            else ("❌已失败" if n.get("node_id") == failed_node_id else "⏳待执行")
        )
        original_summary.append(f"  - {n.get('node_id')} [{n.get('agent_slug', '?')}] {status}")

    agents_str = ", ".join(available_agents) if available_agents else "系统内置"

    memory_block = ""
    if memory_context:
        memory_block = f"\n## 历史经验记忆（参考类似失败的处理方式）:\n{memory_context}\n"

    return f"""你是 AgentPortCore 的 DAG 重规划器。一个多Agent任务的执行过程中出现失败，请重新规划剩余步骤。
{memory_block}
## 原始 DAG 节点:
{chr(10).join(original_summary)}

## 已完成节点结果:
{chr(10).join(completed_summary) if completed_summary else "无"}

## 失败节点:
  - node_id: {failed_node_id}
  - agent: {failed_node_agent}
  - 错误信息: {failed_error[:500]}

## 可用 Agent:
  {agents_str}

请重新规划**剩余未完成节点**的 DAG。要求:
1. 失败节点可以选择替换 Agent 重试，或跳过（如果不影响最终结果）
2. 其他待执行节点可以重新排列、合并或新增
3. 输出严格的 JSON 格式:
{{
  "nodes": [
    {{
      "node_id": "唯一ID (如 retry_{failed_node_id})",
      "agent_slug": "使用的Agent",
      "description": "任务描述",
      "depends_on": ["依赖的node_id列表"]
    }}
  ],
  "waves": [["node_id1"], ["node_id2", "node_id3"]]
}}

只输出 JSON，不要任何解释文字。"""


async def replan_dag(
    *,
    original_nodes: list[dict[str, Any]],
    completed_results: dict[str, Any],
    failed_node_id: str,
    failed_error: str,
    failed_node_agent: str = "",
    available_agents: list[str] | None = None,
    uid: str | None = None,
) -> ReplanResult:
    """调用 LLM 重新规划 DAG"""
    try:
        from agentportcore.engine.application.deps import llm_gateway

        gateway = llm_gateway

        memory_context = ""
        try:
            from agentportcore.engine.agents.memory.procedural_store import ProceduralMemoryStore

            store = ProceduralMemoryStore(uid=uid or "default")
            query = f"{failed_node_agent} {failed_error}"
            memories = await store.retrieve(query, top_k=3)
            if memories:
                lines = []
                for m in memories:
                    content = m.content if hasattr(m, "content") else str(m)
                    lines.append(f"- {content[:300]}")
                memory_context = "\n".join(lines)
        except Exception as mem_exc:
            logger.debug(f"replan memory retrieval failed: {mem_exc}")

        prompt = build_replan_prompt(
            original_nodes=original_nodes,
            completed_results=completed_results,
            failed_node_id=failed_node_id,
            failed_error=failed_error,
            failed_node_agent=failed_node_agent,
            available_agents=available_agents,
            memory_context=memory_context,
        )

        response = await gateway.chat(
            [
                {"role": "system", "content": "你是DAG规划器，只输出JSON。"},
                {"role": "user", "content": prompt},
            ]
        )

        text = response.content if hasattr(response, "content") else str(response)
        text = text.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[1].rsplit("```", 1)[0]

        parsed = json.loads(text)
        nodes = parsed.get("nodes", [])
        waves = parsed.get("waves", [])

        for n in nodes:
            if "depends_on" not in n:
                n["depends_on"] = []

        return ReplanResult(
            success=True,
            new_nodes=nodes,
            new_waves=waves,
            reason="llm_replan_success",
        )

    except json.JSONDecodeError as exc:
        logger.warning(f"LLM replan JSON parse failed: {exc}")
        return ReplanResult(success=False, new_nodes=[], new_waves=[], reason=f"json_parse_error: {exc}")
    except Exception as exc:
        logger.warning(f"LLM replan failed: {exc}")
        return ReplanResult(success=False, new_nodes=[], new_waves=[], reason=f"replan_failed: {exc}")


async def replan_dag_fallback(
    *,
    original_nodes: list[dict[str, Any]],
    failed_node_id: str,
    completed_results: dict[str, Any],
) -> ReplanResult:
    """不调用 LLM 的降级策略：简单跳过失败节点，重新拓扑排序"""
    remaining = []
    for n in original_nodes:
        nid = n.get("node_id", "")
        if nid in completed_results or nid == failed_node_id:
            continue
        remaining.append(n)

    for n in remaining:
        n["depends_on"] = [d for d in n.get("depends_on", []) if d not in (failed_node_id,)]

    waves = _topological_waves(remaining)
    return ReplanResult(
        success=True,
        new_nodes=remaining,
        new_waves=waves,
        reason="fallback_skip_failed",
    )


def _topological_waves(nodes: list[dict[str, Any]]) -> list[list[str]]:
    """Kahn 算法：将节点分成并行 Waves"""
    node_ids = {n["node_id"] for n in nodes}
    in_degree: dict[str, int] = {}
    adjacency: dict[str, list[str]] = {}

    for n in nodes:
        nid = n["node_id"]
        deps = [d for d in n.get("depends_on", []) if d in node_ids]
        in_degree[nid] = len(deps)
        adjacency.setdefault(nid, [])
        for dep in deps:
            adjacency.setdefault(dep, []).append(nid)

    waves: list[list[str]] = []
    queue = [nid for nid, deg in in_degree.items() if deg == 0]

    while queue:
        waves.append(sorted(queue))
        next_queue = []
        for nid in queue:
            for neighbor in adjacency.get(nid, []):
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    next_queue.append(neighbor)
        queue = next_queue

    return waves


async def handle_node_failure_with_replan(
    *,
    failed_node_id: str,
    failed_error: str,
    original_dag_nodes: list[dict[str, Any]],
    completed_results: dict[str, Any],
    available_agents: list[str] | None = None,
    use_llm: bool = True,
    uid: str | None = None,
) -> ReplanResult:
    """处理节点失败，自动选择 LLM 重规划或降级跳过"""
    if use_llm:
        result = await replan_dag(
            original_nodes=original_dag_nodes,
            completed_results=completed_results,
            failed_node_id=failed_node_id,
            failed_error=failed_error,
            available_agents=available_agents,
            uid=uid,
        )
        if result.success and result.new_nodes:
            return result
        logger.warning("LLM replan returned empty, falling back to skip strategy")

    return await replan_dag_fallback(
        original_nodes=original_dag_nodes,
        failed_node_id=failed_node_id,
        completed_results=completed_results,
    )
