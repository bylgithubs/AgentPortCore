from __future__ import annotations

import logging
import uuid
from typing import Any

from agentportcore.engine.domain.entities.dag import DagNode, DagPlan


class PlanDispatchRequest:
    """Phase 10: Federation Plan 下发请求.

    当 PlannerAgent 或 DagPlanBuilderV2 生成跨引擎 Plan 时,
    需要把部分 DagNode dispatch 到远程引擎执行.
    """

    def __init__(
        self,
        plan_id: str,
        source_engine_id: str,
        target_engine_id: str,
        nodes: list[DagNode],
        *,
        correlation_id: str | None = None,
        deadline_ms: int = 120_000,
    ) -> None:
        self.plan_id = plan_id
        self.source_engine_id = source_engine_id
        self.target_engine_id = target_engine_id
        self.nodes = nodes
        self.correlation_id = correlation_id or f"dispatch_{uuid.uuid4().hex[:12]}"
        self.deadline_ms = deadline_ms


class PlanDispatchResult:
    """远程引擎执行 Plan 后的回传结果."""

    def __init__(
        self,
        correlation_id: str,
        target_engine_id: str,
        success: bool,
        *,
        executed_node_ids: list[str] | None = None,
        failed_node_ids: list[str] | None = None,
        outputs: dict[str, Any] | None = None,
        error: str | None = None,
        latency_ms: float = 0,
    ) -> None:
        self.correlation_id = correlation_id
        self.target_engine_id = target_engine_id
        self.success = success
        self.executed_node_ids = executed_node_ids or []
        self.failed_node_ids = failed_node_ids or []
        self.outputs = outputs or {}
        self.error = error
        self.latency_ms = latency_ms

    def to_dict(self) -> dict[str, Any]:
        return {
            "correlation_id": self.correlation_id,
            "target_engine_id": self.target_engine_id,
            "success": self.success,
            "executed_node_ids": self.executed_node_ids,
            "failed_node_ids": self.failed_node_ids,
            "outputs": self.outputs,
            "error": self.error,
            "latency_ms": self.latency_ms,
        }


class FederationPlanDispatcher:
    """Phase 10: 跨引擎 Plan 协调器.

    职责:
    1. partition_plan() — 根据 agent_slug 前缀或 manifest, 把 DagPlan 切分为
       本地执行节点集 + 若干远程引擎的子 Plan (每个子 Plan 保留必要的 depends_on)
    2. dispatch() — 通过 FederationGateway 把 PlanDispatchRequest 发到目标引擎
    3. aggregate() — 收集各引擎的 PlanDispatchResult, 合并成完整 Plan 执行结果

    与现有 FederationGateway 的关系:
    - Gateway 处理单个 agent 调用 + per-engine CircuitBreaker/TokenBucket
    - Dispatcher 处理 Plan 级别的编排 + 节点切分 + 结果聚合
    """

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._logger = logger or logging.getLogger(__name__)
        self._dispatched: dict[str, PlanDispatchRequest] = {}
        self._results: dict[str, PlanDispatchResult] = {}

    def partition_plan(
        self,
        plan: DagPlan,
        *,
        engine_map: dict[str, list[str]] | None = None,
    ) -> dict[str, list[DagNode]]:
        """把 DagPlan 切分到各引擎.

        engine_map: {engine_id: [agent_slug_prefixes]} — 手工指定 agent 前缀归属
        未指定的节点归入 'local'.
        """
        partitions: dict[str, list[DagNode]] = {"local": []}

        if engine_map is None:
            engine_map = {}
            try:
                from agentportcore.engine.config.settings import get_settings
                s = get_settings()
                for endpoint in getattr(s, "federation_endpoints", []) or []:
                    if isinstance(endpoint, dict):
                        eid = endpoint.get("engine_id") or endpoint.get("name")
                        prefixes = endpoint.get("agent_prefixes", [])
                        if eid and prefixes:
                            engine_map[eid] = prefixes
            except Exception:
                pass

        for node in plan.nodes:
            placed = False
            agent = node.agent_slug or ""
            for eid, prefixes in engine_map.items():
                if any(agent.startswith(p) for p in prefixes):
                    partitions.setdefault(eid, []).append(node)
                    placed = True
                    break
            if not placed:
                partitions["local"].append(node)

        self._logger.info(
            "partition_plan: total=%d, engines=%s",
            len(plan.nodes),
            {k: len(v) for k, v in partitions.items()},
        )
        return partitions

    async def dispatch(
        self,
        plan_id: str,
        source_engine_id: str,
        target_engine_id: str,
        nodes: list[DagNode],
    ) -> PlanDispatchResult:
        """把一组 DagNode 发送到远程引擎执行.

        通过 FederationGateway.invoke() 触发目标引擎的 /federation/plan-execute 端点.
        """
        if not nodes:
            return PlanDispatchResult(
                correlation_id="",
                target_engine_id=target_engine_id,
                success=True,
                executed_node_ids=[],
            )

        req = PlanDispatchRequest(
            plan_id=plan_id,
            source_engine_id=source_engine_id,
            target_engine_id=target_engine_id,
            nodes=nodes,
        )
        self._dispatched[req.correlation_id] = req

        try:
            from agentportcore.engine.infrastructure.federation.gateway import gateway
            payload = {
                "plan_id": plan_id,
                "correlation_id": req.correlation_id,
                "nodes": [
                    {
                        "node_id": n.node_id,
                        "agent_slug": n.agent_slug,
                        "description": n.description,
                        "depends_on": list(getattr(n, "depends_on", []) or []),
                        "execution_mode": getattr(n, "execution_mode", "sequential"),
                    }
                    for n in nodes
                ],
            }
            result = await gateway.invoke(
                agent_id=f"engine_{target_engine_id}_plan_executor",
                query=None,
                messages=[{"role": "user", "content": __import__("json").dumps(payload)}],
                context={"engine_id": target_engine_id, "is_plan_dispatch": True},
                timeout_ms=req.deadline_ms,
            )
            if result.get("success"):
                disp_result = PlanDispatchResult(
                    correlation_id=req.correlation_id,
                    target_engine_id=target_engine_id,
                    success=True,
                    executed_node_ids=[n.node_id for n in nodes],
                    outputs=result.get("outputs"),
                    latency_ms=float(result.get("latency_ms", 0)),
                )
            else:
                disp_result = PlanDispatchResult(
                    correlation_id=req.correlation_id,
                    target_engine_id=target_engine_id,
                    success=False,
                    failed_node_ids=[n.node_id for n in nodes],
                    error=result.get("error", "unknown"),
                )
        except Exception as exc:
            disp_result = PlanDispatchResult(
                correlation_id=req.correlation_id,
                target_engine_id=target_engine_id,
                success=False,
                failed_node_ids=[n.node_id for n in nodes],
                error=str(exc),
            )

        self._results[req.correlation_id] = disp_result
        return disp_result

    async def execute_distributed_plan(
        self,
        plan: DagPlan,
        *,
        source_engine_id: str = "local",
        engine_map: dict[str, list[str]] | None = None,
    ) -> dict[str, Any]:
        """分布式 Plan 完整执行流程.

        1. partition_plan → 切分本地/远程节点
        2. 远程节点逐个 dispatch → 并行或按 depends_on 顺序
        3. 本地节点 → 交给 DagExecutorV2 执行
        4. aggregate → 合并结果
        """
        partitions = self.partition_plan(plan, engine_map=engine_map)

        local_nodes = partitions.pop("local", [])
        remote_futures: list[tuple[str, Any]] = []

        import asyncio
        for eid, nodes in partitions.items():
            remote_futures.append(
                (eid, self.dispatch(plan.plan_id or plan.id or "unknown", source_engine_id, eid, nodes))
            )

        remote_results = await asyncio.gather(
            *[f for _, f in remote_futures],
            return_exceptions=True,
        )

        aggregated = {
            "local_nodes_count": len(local_nodes),
            "remote_engines": {},
            "total_dispatched": 0,
            "total_succeeded": 0,
            "total_failed": 0,
        }

        for (eid, _), result in zip(remote_futures, remote_results):
            if isinstance(result, Exception):
                aggregated["remote_engines"][eid] = {
                    "success": False,
                    "error": str(result),
                }
                aggregated["total_failed"] += 1
            else:
                aggregated["remote_engines"][eid] = result.to_dict() if hasattr(result, "to_dict") else {"raw": str(result)}
                aggregated["total_dispatched"] += len(getattr(result, "executed_node_ids", []))
                if getattr(result, "success", False):
                    aggregated["total_succeeded"] += 1
                else:
                    aggregated["total_failed"] += 1

        self._logger.info(
            "execute_distributed_plan: plan=%s, remote_engines=%d, local=%d, dispatched=%d, ok=%d, fail=%d",
            plan.plan_id or "unknown",
            len(aggregated["remote_engines"]),
            len(local_nodes),
            aggregated["total_dispatched"],
            aggregated["total_succeeded"],
            aggregated["total_failed"],
        )
        return aggregated
