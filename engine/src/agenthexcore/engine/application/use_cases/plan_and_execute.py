from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from loguru import logger


@dataclass
class ExecutionBudget:
    """DAG 执行资源预算"""

    max_total_tokens: int = 100_000
    max_duration_seconds: int = 600
    max_parallel_nodes: int = 4
    per_node_timeout_seconds: int = 120


@dataclass
class NodeResult:
    node_id: str
    success: bool
    output: str = ""
    error: str | None = None
    latency_ms: float = 0.0
    token_usage: int = 0


@dataclass
class DagExecutionResult:
    results: dict[str, NodeResult] = field(default_factory=dict)
    total_waves: int = 0
    completed_nodes: int = 0
    failed_nodes: int = 0
    skipped_nodes: int = 0
    total_latency_ms: float = 0.0
    verify_passed: bool | None = None


class AdaptiveDagExecutor:
    """自适应 DAG 执行器

    特性：
    1. Kahn 拓扑排序 + Wave 并行执行
    2. 动态并行度：根据 LLM 调用成功率实时调整
    3. 资源预算：token + 时间双重约束
    4. 失败熔断：依赖节点失败时跳过下游
    """

    def __init__(self) -> None:
        self._recent_failures: list[bool] = []
        self._failure_window_size = 10

    async def execute(
        self,
        plan: Any,
        run_handler: Any,
        *,
        budget: ExecutionBudget | None = None,
        cancel_checker: Any = None,
    ) -> DagExecutionResult:
        budget = budget or ExecutionBudget()
        result = DagExecutionResult(total_waves=len(plan.waves))
        start_time = time.time()
        remaining_budget = budget.max_total_tokens
        active_parallel = budget.max_parallel_nodes

        node_map = {n.node_id: n for n in plan.nodes}
        completed: set[str] = set()
        failed: set[str] = set()

        for wave_idx, wave_node_ids in enumerate(plan.waves):
            if cancel_checker and cancel_checker():
                logger.info("DAG execution cancelled")
                break

            wave_start = time.time()

            actionable = []
            for node_id in wave_node_ids:
                node = node_map.get(node_id)
                if node is None:
                    continue
                if node_id in completed or node_id in failed:
                    continue
                deps_failed = any(d in failed for d in node.depends_on)
                if deps_failed:
                    result.skipped_nodes += 1
                    failed.add(node_id)
                    continue
                actionable.append(node)

            if not actionable:
                continue

            current_parallel = min(active_parallel, len(actionable))
            batch = actionable[:current_parallel]

            import asyncio

            tasks = [self._run_single(node, run_handler) for node in batch]
            node_results = await asyncio.gather(*tasks, return_exceptions=True)

            wave_latency = (time.time() - wave_start) * 1000
            result.total_latency_ms += wave_latency

            any_failure = False
            for node, nr in zip(batch, node_results, strict=False):
                if isinstance(nr, Exception):
                    node_result = NodeResult(
                        node_id=node.node_id,
                        success=False,
                        error=str(nr),
                    )
                    any_failure = True
                else:
                    node_result = nr
                    if not node_result.success:
                        any_failure = True
                    else:
                        remaining_budget -= node_result.token_usage
                        completed.add(node.node_id)
                        result.completed_nodes += 1

                if not node_result.success:
                    failed.add(node.node_id)
                    result.failed_nodes += 1

                result.results[node.node_id] = node_result

            self._record_failure(any_failure)
            active_parallel = self._adjust_parallel(budget.max_parallel_nodes)

            elapsed = time.time() - start_time
            if remaining_budget <= 0 or elapsed >= budget.max_duration_seconds:
                logger.warning(f"DAG budget exhausted at wave {wave_idx}")
                break

        if plan.verify_node and plan.verify_node.node_id not in failed:
            verify_result = result.results.get(plan.verify_node.node_id)
            result.verify_passed = verify_result.success if verify_result else None

        return result

    async def _run_single(self, node: Any, run_handler: Any) -> NodeResult:
        import time

        start = time.time()
        try:
            output = await run_handler(node, {})
            latency = (time.time() - start) * 1000
            token_usage = len(str(output)) // 4 if output else 0
            return NodeResult(
                node_id=node.node_id,
                success=True,
                output=str(output)[:5000] if output else "",
                latency_ms=latency,
                token_usage=token_usage,
            )
        except Exception as exc:
            latency = (time.time() - start) * 1000
            return NodeResult(
                node_id=node.node_id,
                success=False,
                error=str(exc)[:2000],
                latency_ms=latency,
            )

    def _record_failure(self, failed: bool) -> None:
        self._recent_failures.append(failed)
        if len(self._recent_failures) > self._failure_window_size:
            self._recent_failures.pop(0)

    def _adjust_parallel(self, max_parallel: int) -> int:
        if len(self._recent_failures) < 3:
            return max_parallel
        failure_rate = sum(self._recent_failures) / len(self._recent_failures)
        if failure_rate > 0.5:
            return max(1, max_parallel // 2)
        elif failure_rate > 0.2:
            return max(1, max_parallel - 1)
        return max_parallel
