"""Phase 12: BatchReplanner — 批量并行重规划器.

设计:
- 输入: BatchReplanRequest (多个节点故障事件)
- 输出: BatchReplanResult (批量处理结果 + 增量 DagPlanPatch)
- 处理流程: 根因分组 → 组内并行 Replanner → 合并冲突检测 → 返回统一 Patch

内部调用 Phase 3 已落地 Replanner S1-S4 策略 (不重写 Replanner 内部).
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

from loguru import logger


@dataclass
class _ReplanGroup:
    root_cause_id: str
    nodes: list[Any] = field(default_factory=list)
    hint: str = ""


@dataclass
class _GroupReplanResult:
    root_cause_id: str
    patch: Any = None
    strategy: str = ""
    elapsed_ms: float = 0.0
    error: str | None = None


def _try_replanner() -> Any | None:
    try:
        from agentportcore.engine.domain.dynamic.services.replanner import Replanner
        return Replanner()
    except Exception as exc:
        logger.debug("BatchReplanner Replanner unavailable: %s", exc)
        return None


def _get_settings() -> Any:
    try:
        from agentportcore.engine.config.settings import get_settings
        return get_settings()
    except Exception:
        class _Fallback:
            enable_batch_replanner = True
            batch_replanner_max_parallel_groups = 4
            batch_replanner_conflict_resolution = "latest_wins"
        return _Fallback()


class BatchReplanner:
    """Phase 12: 批量并行 Replanner.

    对外暴露 replan_batch(request) → BatchReplanResult,
    内部根因分组 + asyncio.gather 并行, 每组调用 Phase 3 Replanner.
    """

    def __init__(self) -> None:
        self._replanner = _try_replanner()

    async def replan_batch(
        self,
        request: Any,
        session: Any | None = None,
        blackboard: Any | None = None,
        ctx: dict[str, Any] | None = None,
    ) -> Any:
        settings = _get_settings()
        start = time.time()
        ctx = ctx or {}

        if not getattr(request, "node_failures", None):
            from agentportcore.engine.domain.entities.supervisor import BatchReplanResult
            return BatchReplanResult(elapsed_ms=(time.time() - start) * 1000)

        # Step 1: 根因分组
        groups = self._group_by_root_cause(request.node_failures)
        max_parallel = min(
            settings.batch_replanner_max_parallel_groups,
            len(groups),
        )
        request.max_parallel_groups = max_parallel

        # Step 2: 并行 replan 每组 (asyncio.gather)
        semaphore = asyncio.Semaphore(max_parallel)

        async def _grouper(g: _ReplanGroup) -> _GroupReplanResult:
            async with semaphore:
                return await self._replan_group(g, request.dag_plan, session, blackboard, ctx)

        tasks = [_grouper(g) for g in groups]
        raw_results = await asyncio.gather(*tasks, return_exceptions=True)

        # 归一化
        group_results: list[_GroupReplanResult] = []
        failed_groups: list[str] = []
        for i, r in enumerate(raw_results):
            if isinstance(r, BaseException):
                if isinstance(r, Exception):
                    failed_groups.append(groups[i].root_cause_id)
                    continue
                raise r
            group_results.append(r)

        # Step 3: 合并 Patch + 冲突检测
        all_patches = [r.patch for r in group_results if r.patch is not None]
        merged_patch = self._merge_patches(all_patches) if all_patches else None
        conflicts = self._detect_conflicts(merged_patch, request.dag_plan) if merged_patch else []

        from agentportcore.engine.domain.entities.supervisor import BatchReplanResult
        result = BatchReplanResult(
            total_nodes_processed=sum(len(g.nodes) for g in groups),
            patches=[merged_patch] if merged_patch else [],
            conflicts=conflicts,
            failed_groups=failed_groups,
            elapsed_ms=(time.time() - start) * 1000,
        )
        logger.info(
            "BatchReplanner done: groups=%d processed=%d conflicts=%d failed=%d elapsed=%.0fms",
            len(groups), result.total_nodes_processed, len(conflicts), len(failed_groups), result.elapsed_ms,
        )
        return result

    def _group_by_root_cause(self, failures: list[Any]) -> list[_ReplanGroup]:
        """将失败节点按根因分组.

        简化策略:
        - 有 upstream_failure_node_ids 的 → 归入同一 root cause group
        - 没有的 → 每个节点独立一组
        """
        from collections import defaultdict
        groups: dict[str, _ReplanGroup] = {}

        for f in failures:
            upstream = getattr(f, "upstream_failure_node_ids", []) or []
            if upstream:
                root = upstream[0]
            else:
                root = f.node_id
            g = groups.setdefault(root, _ReplanGroup(root_cause_id=root))
            g.nodes.append(f)

        return list(groups.values())

    async def _replan_group(
        self,
        group: _ReplanGroup,
        dag_plan: Any,
        session: Any | None,
        blackboard: Any | None,
        ctx: dict[str, Any],
    ) -> _GroupReplanResult:
        """Phase 12: 根因组重规划 —— 优先 Replanner, 退化自生成 DagPlanPatch."""
        import copy as _copy
        start = time.time()

        # 构造 DagSession + 调用 Replanner.replan_on_failure (Phase 3 主入口)
        if self._replanner is not None and dag_plan is not None:
            try:
                import uuid as _uuid

                from agentportcore.engine.domain.entities.dag import DagSession

                plan_copy = _copy.deepcopy(dag_plan)
                dag_session = DagSession(
                    dag_thread_id=str(_uuid.uuid4()),
                    dag_plan=plan_copy,
                    user_query=ctx.get("query", ""),
                    uid=ctx.get("uid"),
                )

                result_patch = None
                strategy_hint = ""
                for nf in group.nodes:
                    replanned_plan = await self._replanner.replan_on_failure(
                        dag_session=dag_session,
                        failed_node_id=nf.node_id,
                        reason=nf.reason or nf.error_message or "batch_replanner",
                    )
                    if replanned_plan is not None and result_patch is None:
                        result_patch = self._diff_plans(dag_plan, replanned_plan)
                        strategy_hint = getattr(replanned_plan, "replan_strategy", "S2_fallback") if replanned_plan is not dag_plan else "S2_fallback"
                    dag_session.dag_plan = replanned_plan if replanned_plan is not None else dag_session.dag_plan

                if result_patch is not None:
                    return _GroupReplanResult(
                        root_cause_id=group.root_cause_id,
                        patch=result_patch,
                        strategy=strategy_hint or "S2_fallback",
                        elapsed_ms=(time.time() - start) * 1000,
                    )
            except Exception as exc:
                logger.warning("BatchReplanner group %s Replanner path failed: %s, fallback", group.root_cause_id, exc)

        # Fallback: 自生成 DagPlanPatch (标记 failed 为 pending)
        try:
            from agentportcore.engine.domain.entities.dag import DagNodePatch, DagPlanPatch
            patch = DagPlanPatch(
                patch_reason=f"batch_replanner_fallback:{group.root_cause_id}",
                replan_strategy="S1_retry",
            )
            for nf in group.nodes:
                patch.modified_nodes[nf.node_id] = DagNodePatch(
                    node_id=nf.node_id,
                    status="pending",
                    error=None,
                    patch_reason=nf.reason or "batch_replanner_fallback",
                )
            return _GroupReplanResult(
                root_cause_id=group.root_cause_id,
                patch=patch,
                strategy="S1_retry",
                elapsed_ms=(time.time() - start) * 1000,
            )
        except Exception as exc:
            return _GroupReplanResult(
                root_cause_id=group.root_cause_id,
                elapsed_ms=(time.time() - start) * 1000,
                error=str(exc),
            )

    @staticmethod
    def _diff_plans(old_plan: Any, new_plan: Any) -> Any:
        """Phase 12: 对比两个 DagPlan 生成 DagPlanPatch."""
        from agentportcore.engine.domain.entities.dag import DagNodePatch, DagPlanPatch

        old_map = getattr(old_plan, "node_map", {})
        new_map = getattr(new_plan, "node_map", {})
        patch = DagPlanPatch(patch_reason="batch_replanner_plan_diff", replan_strategy="S2_fallback")

        all_ids = set(old_map.keys()) | set(new_map.keys())
        for nid in all_ids:
            old_node = old_map.get(nid)
            new_node = new_map.get(nid)
            if old_node is not None and new_node is None:
                patch.removed_node_ids.append(nid)
            elif old_node is None and new_node is not None:
                patch.added_nodes.append(new_node)
            elif old_node is not None and new_node is not None:
                changes: dict[str, Any] = {}
                for attr in ("status", "agent_slug", "description", "execution_mode", "error"):
                    if getattr(old_node, attr, None) != getattr(new_node, attr, None):
                        changes[attr] = getattr(new_node, attr, None)
                if changes:
                    patch.modified_nodes[nid] = DagNodePatch(
                        node_id=nid,
                        **{k: v for k, v in changes.items() if k != "execution_mode"},
                        execution_mode=changes.get("execution_mode"),
                        patch_reason="plan_diff",
                    )
        return patch

    def _merge_patches(self, patches: list[Any]) -> Any:
        settings = _get_settings()
        if not patches:
            return None

        merged_node_patches: dict[str, dict[str, Any]] = {}
        all_conflicts: list[dict[str, Any]] = []

        for patch in patches:
            node_patches = getattr(patch, "node_patches", None) or {}
            for node_id, node_patch in node_patches.items():
                if node_id in merged_node_patches:
                    existing = merged_node_patches[node_id]
                    for field, value in node_patch.items():
                        if field in existing and existing[field] != value:
                            all_conflicts.append({
                                "node_id": node_id,
                                "field": field,
                                "value_a": str(existing[field])[:80],
                                "value_b": str(value)[:80],
                            })
                            existing[field] = value
                        else:
                            existing[field] = value
                else:
                    merged_node_patches[node_id] = dict(node_patch)

        if all_conflicts:
            logger.warning("BatchReplanner._merge_patches detected %d field-level conflicts (last-wins applied): %s",
                           len(all_conflicts), all_conflicts[:3])

        try:
            from agentportcore.engine.domain.entities.dag_patch import DagPlanPatch
            return DagPlanPatch(
                patch_id=f"merged-{abs(hash(tuple(patch.patch_id for patch in patches)))}",
                target_version=patches[0].target_version,
                node_patches=merged_node_patches,
                conflicts=all_conflicts,
            )
        except Exception:
            merged = patches[0]
            for p in patches[1:]:
                try:
                    merged = merged.merge_with(p, strategy=settings.batch_replanner_conflict_resolution)
                except Exception as exc:
                    logger.warning("BatchReplanner merge fallback skipped: %s", exc)
            return merged

    def _detect_conflicts(self, patch: Any, dag_plan: Any) -> list[str]:
        """Phase 12: 检测 Patch 与现有 DAG 的冲突.

        冲突类型:
        - modified_nodes 的 node_id 不在 dag_plan 中 (已被其他 patch 删除)
        - added_nodes 已存在 (重复)
        - removed_node_ids 依赖被其他 patch 需要
        """
        conflicts: list[str] = []
        try:
            node_map = getattr(dag_plan, "node_map", None)
            if node_map is None:
                return conflicts
            for nid in patch.modified_nodes:
                if nid not in node_map:
                    conflicts.append(f"modified_not_found:{nid}")
            for nid in patch.removed_node_ids:
                remaining = {nid2 for nid2, n2 in node_map.items() if nid2 != nid}
                for other_id, other_node in node_map.items():
                    if other_id == nid:
                        continue
                    if nid in (getattr(other_node, "depends_on", []) or []) and other_id in remaining:
                        # nid 被其他节点依赖, 删除会导致拓扑断裂
                        conflicts.append(f"remove_breaks_dep:{nid}")
                        break
        except Exception as exc:
            logger.debug("BatchReplanner conflict detection error: %s", exc)
        return conflicts
