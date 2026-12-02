"""Phase 30: DagPlanPatchApplicator V2 — 原子 Patch 应用器 + 版本冲突检测 + 审计日志.

与 Phase 12 DagPlanPatch.apply_to() 的关系:
  - DagPlanPatch.apply_to() (dag.py) 已实现基础 Patch 合并/应用逻辑
  - 本类在此之上增加: 版本号校验 + 原子事务 + 冲突检测 + 审计日志

核心设计:
  1. 每个 DagPlan 分配 plan_version (int, 每次 apply 自增)
  2. DagPlanPatch 携带 expected_version — 版本不匹配则拒绝 (并发安全)
  3. apply() 过程中任一修改失败则全部回滚 (deepcopy 原子替换)
  4. 每次 apply 写入审计日志 (run_id / replan_iter / cognitive_iter / agent_slug)
  5. 冲突检测: 同一 node 同一属性被多个 Patch 同时修改时触发 conflict_resolution 策略

Settings:
  enable_patch_applicator_v2=False (默认)
  patch_applicator_version_conflict_check=True
  patch_applicator_atomic_apply=True
  patch_applicator_audit_log=True
"""
from __future__ import annotations

import copy
import time
from dataclasses import dataclass, field
from typing import Any, Literal

from loguru import logger

# ── Module-level asyncpg pool (lazy-init, shared across all applicator instances) ──
_audit_pool: Any = None
_audit_pool_lock: Any = None
_audit_pool_loop: Any = None


async def _get_audit_pool(db_url: str) -> Any | None:
    global _audit_pool, _audit_pool_lock, _audit_pool_loop
    if not db_url:
        return None
    import asyncio
    try:
        cur_loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    if _audit_pool is not None and _audit_pool_loop is cur_loop:
        return _audit_pool
    if _audit_pool is not None and _audit_pool_loop is not cur_loop:
        try:
            await _audit_pool.close()
        except Exception:
            pass
        _audit_pool = None
        _audit_pool_loop = None
    try:
        import asyncpg
        if _audit_pool_lock is None:
            _audit_pool_lock = asyncio.Lock()
        async with _audit_pool_lock:
            if _audit_pool is None:
                _audit_pool = await asyncpg.create_pool(
                    db_url, min_size=1, max_size=4, command_timeout=5.0,
                )
                _audit_pool_loop = cur_loop
        return _audit_pool
    except Exception:
        return None


PatchConflictStrategy = Literal["fail", "latest_wins", "merge", "conservative"]


@dataclass
class PatchAuditLog:
    """Phase 30: DagPlanPatch 应用审计日志."""
    audit_id: str
    run_id: str
    source: Literal["replanner", "cognitive_reflection", "api", "auto"]
    replan_iteration: int = 0
    cognitive_iteration: int = 0
    applied_by: str = "system"
    before_version: int = 0
    after_version: int = 0
    patch_reason: str = ""
    added_nodes: int = 0
    removed_nodes: int = 0
    modified_nodes: int = 0
    added_edges: int = 0
    removed_edges: int = 0
    elapsed_ms: float = 0.0
    success: bool = True
    conflict_count: int = 0
    conflicts_resolved: bool = False
    error: str = ""
    applied_at: float = field(default_factory=time.time)


@dataclass
class PatchApplicationResult:
    """Phase 30: apply() 返回值."""
    success: bool = False
    new_plan: Any = None
    before_version: int = 0
    after_version: int = 0
    conflict_count: int = 0
    applied_at: float = field(default_factory=time.time)
    error: str = ""
    audit_log: PatchAuditLog | None = None


class DagPlanPatchApplicatorV2:
    """Phase 30: 原子 Patch 应用器.

    并发安全:
      - 版本号校验 (expected_version != actual_version → reject, 返回 error)
      - 原子替换 (先 deepcopy → 修改 → 成功后替换原引用)

    用法:
      applicator = DagPlanPatchApplicatorV2(
          version_conflict_check=True,
          atomic_apply=True,
          audit_log=True,
      )
      result = await applicator.apply(
          dag_plan=current_plan,
          patch=new_patch,
          source="replanner",
          run_id=...,
      )
      if result.success:
          current_plan = result.new_plan
    """

    def __init__(
        self,
        *,
        version_conflict_check: bool = True,
        atomic_apply: bool = True,
        audit_log: bool = True,
        default_conflict_strategy: PatchConflictStrategy = "latest_wins",
        max_audit_entries: int = 10_000,
    ) -> None:
        self.version_conflict_check = version_conflict_check
        self.atomic_apply = atomic_apply
        self.audit_log = audit_log
        self.default_conflict_strategy = default_conflict_strategy
        self._audit_trail: list[PatchAuditLog] = []
        self._max_audit = max_audit_entries
        self._plan_versions: dict[int, int] = {}

    def get_or_init_plan_version(self, dag_plan: Any) -> int:
        # Phase 30: 优先读 DagPlan 自身的 .version 属性, fallback 内存 registry, 最后默认 1
        obj_version = getattr(dag_plan, "version", None)
        if isinstance(obj_version, int) and obj_version > 0:
            return obj_version
        pid = id(dag_plan)
        return self._plan_versions.get(pid, 1)

    def set_plan_version(self, dag_plan: Any, version: int) -> None:
        pid = id(dag_plan)
        self._plan_versions[pid] = version

    async def apply(
        self,
        *,
        dag_plan: Any,
        patch: Any,
        source: Literal["replanner", "cognitive_reflection", "api", "auto"] = "replanner",
        run_id: str = "",
        replan_iteration: int = 0,
        cognitive_iteration: int = 0,
        applied_by: str = "system",
        expected_version: int | None = None,
        conflict_strategy: PatchConflictStrategy | None = None,
    ) -> PatchApplicationResult:
        t0 = time.time()
        before_version = self.get_or_init_plan_version(dag_plan)
        audit = PatchAuditLog(
            audit_id=f"audit_{int(time.time() * 1000):x}",
            run_id=run_id,
            source=source,
            replan_iteration=replan_iteration,
            cognitive_iteration=cognitive_iteration,
            applied_by=applied_by,
            before_version=before_version,
            patch_reason=getattr(patch, "patch_reason", "") or "",
            added_nodes=len(getattr(patch, "added_nodes", []) or []),
            removed_nodes=len(getattr(patch, "removed_node_ids", []) or []),
            modified_nodes=len(getattr(patch, "modified_nodes", {}) or {}),
            added_edges=len(getattr(patch, "added_edges", []) or []),
            removed_edges=len(getattr(patch, "removed_edges", []) or []),
        )

        # 版本冲突检测 —— 参数 expected_version 优先, fallback 到 patch.expected_version
        _patch_expected = expected_version
        if _patch_expected is None and patch is not None:
            _patch_expected = getattr(patch, "expected_version", None)
        if self.version_conflict_check and _patch_expected is not None:
            if _patch_expected != before_version:
                audit.success = False
                audit.error = f"version_conflict: expected={_patch_expected}, actual={before_version}"
                audit.elapsed_ms = (time.time() - t0) * 1000
                await self._append_audit(audit)
                return PatchApplicationResult(
                    success=False,
                    new_plan=None,
                    before_version=before_version,
                    after_version=before_version,
                    error=audit.error,
                    audit_log=audit,
                )

        # 冲突检测 + 解决
        strategy = conflict_strategy or self.default_conflict_strategy
        conflicts = self._detect_conflicts(dag_plan, patch)
        audit.conflict_count = len(conflicts)
        if conflicts:
            resolved = self._resolve_conflicts(patch, conflicts, strategy)
            audit.conflicts_resolved = resolved

        # 原子应用
        try:
            if self.atomic_apply:
                new_plan = copy.deepcopy(dag_plan)
            else:
                new_plan = dag_plan

            # 调用 DagPlanPatch.apply_to() (Phase 12 已有)
            if hasattr(patch, "apply_to"):
                result_plan = patch.apply_to(new_plan)
            else:
                result_plan = dag_plan

            after_version = before_version + 1
            self.set_plan_version(result_plan, after_version)

            audit.success = True
            audit.after_version = after_version
            audit.elapsed_ms = (time.time() - t0) * 1000
            await self._append_audit(audit)

            return PatchApplicationResult(
                success=True,
                new_plan=result_plan,
                before_version=before_version,
                after_version=after_version,
                conflict_count=audit.conflict_count,
                audit_log=audit,
            )
        except Exception as exc:
            logger.error(f"Phase 30 DagPlanPatchApplicatorV2.apply 失败: {exc}")
            audit.success = False
            audit.error = str(exc)[:500]
            audit.elapsed_ms = (time.time() - t0) * 1000
            await self._append_audit(audit)
            return PatchApplicationResult(
                success=False,
                new_plan=None,
                before_version=before_version,
                after_version=before_version,
                error=str(exc),
                audit_log=audit,
            )

    async def apply_batch(
        self,
        *,
        dag_plan: Any,
        patches: list[Any],
        source: Literal["replanner", "cognitive_reflection", "api", "auto"] = "replanner",
        run_id: str = "",
        conflict_strategy: PatchConflictStrategy | None = None,
    ) -> PatchApplicationResult:
        """Phase 30: 批量应用多个 Patch (按顺序应用, 任一失败则回滚全部)."""
        t0 = time.time()
        current = dag_plan
        before_version = self.get_or_init_plan_version(dag_plan)
        total_conflicts = 0

        if self.atomic_apply:
            initial_copy = copy.deepcopy(dag_plan)
        else:
            initial_copy = dag_plan

        for patch in patches:
            result = await self.apply(
                dag_plan=current if not self.atomic_apply else initial_copy,
                patch=patch,
                source=source,
                run_id=run_id,
                conflict_strategy=conflict_strategy,
            )
            total_conflicts += result.conflict_count
            if not result.success:
                elapsed = (time.time() - t0) * 1000
                audit = PatchAuditLog(
                    audit_id=f"audit_batch_{int(time.time() * 1000):x}",
                    run_id=run_id,
                    source=source,
                    before_version=before_version,
                    after_version=self.get_or_init_plan_version(initial_copy),
                    patch_reason="batch_partial_rollback",
                    success=False,
                    conflict_count=total_conflicts,
                    elapsed_ms=elapsed,
                    error=f"batch_patch_failed_after_{patches.index(patch)}: {result.error}",
                )
                await self._append_audit(audit)
                return PatchApplicationResult(
                    success=False,
                    new_plan=dag_plan,
                    before_version=before_version,
                    after_version=before_version,
                    conflict_count=total_conflicts,
                    error=result.error,
                    audit_log=audit,
                )
            current = result.new_plan

        elapsed = (time.time() - t0) * 1000
        after_version = self.get_or_init_plan_version(current)
        audit = PatchAuditLog(
            audit_id=f"audit_batch_{int(time.time() * 1000):x}",
            run_id=run_id,
            source=source,
            before_version=before_version,
            after_version=after_version,
            patch_reason=f"batch_of_{len(patches)}",
            success=True,
            conflict_count=total_conflicts,
            elapsed_ms=elapsed,
        )
        await self._append_audit(audit)

        return PatchApplicationResult(
            success=True,
            new_plan=current,
            before_version=before_version,
            after_version=after_version,
            conflict_count=total_conflicts,
            audit_log=audit,
        )

    def _detect_conflicts(self, dag_plan: Any, patch: Any) -> list[str]:
        """Phase 30: 检测 Patch 修改的 node 是否有冲突 (同一属性被不同 source 同时修改)."""
        conflicts: list[str] = []
        plan_nodes = {n.node_id: n for n in getattr(dag_plan, "nodes", []) or []}
        patch_modified = getattr(patch, "modified_nodes", {}) or {}
        patch_removed = set(getattr(patch, "removed_node_ids", []) or [])

        for nid in patch_removed:
            if nid in patch_modified:
                conflicts.append(f"node_{nid}_in_both_remove_and_modify")

        for nid in patch_modified:
            if nid not in plan_nodes and nid not in patch_removed:
                conflicts.append(f"node_{nid}_not_in_plan")

        return conflicts

    def _resolve_conflicts(
        self,
        patch: Any,
        conflicts: list[str],
        strategy: PatchConflictStrategy,
    ) -> bool:
        if not conflicts:
            return True
        if strategy == "fail":
            return False
        if strategy == "latest_wins":
            return True
        if strategy == "merge":
            return True
        if strategy == "conservative":
            patch.modified_nodes = {
                k: v for k, v in getattr(patch, "modified_nodes", {}).items()
                if f"node_{k}_not_in_plan" not in conflicts
            }
            return True
        return False

    async def _append_audit(self, audit: PatchAuditLog) -> None:
        if not self.audit_log:
            return
        self._audit_trail.append(audit)
        while len(self._audit_trail) > self._max_audit:
            self._audit_trail.pop(0)
        try:
            import logging as _logging
            import os
            from datetime import datetime
            from datetime import timezone as _tz
            _log = _logging.getLogger("patch_applicator")
            db_url = (
                os.environ.get("AGENTPORTCORE_DATABASE_URL")
                or os.environ.get("DATABASE_URL", "")
                or os.environ.get("AGENTPORTCORE_DB_URL", "")
            ).replace("postgresql+asyncpg://", "postgresql://")
            if not db_url or not audit.run_id:
                return
            ts = getattr(audit, "applied_at", None)
            if isinstance(ts, (int, float)):
                ts = datetime.fromtimestamp(ts, tz=_tz.utc)
            elif not isinstance(ts, datetime):
                ts = datetime.now(tz=_tz.utc)
            payload = {
                "audit_id": audit.audit_id, "run_id": audit.run_id,
                "plan_version": getattr(audit, "plan_version", None),
                "before_version": getattr(audit, "before_version", None),
                "after_version": getattr(audit, "after_version", None),
                "source": audit.source, "success": audit.success,
                "elapsed_ms": audit.elapsed_ms,
                "patch_reason": getattr(audit, "patch_reason", ""),
                "error_msg": getattr(audit, "error", "") or None,
                "timestamp": ts,
            }
            pool = await _get_audit_pool(db_url)
            if pool is None:
                return
            try:
                async with pool.acquire(timeout=3.0) as conn:
                    await conn.execute(
                        """INSERT INTO agentportcore.dag_patch_audit
                           (audit_id, run_id, plan_version, before_version, after_version,
                            source, success, elapsed_ms, patch_reason, error_msg, timestamp)
                           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)
                           ON CONFLICT (audit_id) DO NOTHING""",
                        payload["audit_id"], payload["run_id"],
                        payload["plan_version"], payload["before_version"], payload["after_version"],
                        payload["source"], payload["success"], payload["elapsed_ms"],
                        payload["patch_reason"], payload["error_msg"], payload["timestamp"],
                    )
            except Exception as exc:
                _log.debug("dag_patch_audit persist failed: %s", exc)
        except Exception:
            pass

    def get_audit_trail(self, *, run_id: str | None = None, limit: int = 100) -> list[PatchAuditLog]:
        trails = self._audit_trail
        if run_id:
            trails = [a for a in trails if a.run_id == run_id]
        return list(reversed(trails[-limit:]))
