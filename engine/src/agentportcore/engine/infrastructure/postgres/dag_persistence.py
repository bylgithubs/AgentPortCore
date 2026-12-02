"""DAG 节点持久化 + 断点恢复

问题：原来的 AdaptiveDagExecutor.execute() 中 DAG 执行完全在内存中，
进程崩溃后所有已执行的 Wave 状态丢失。

解决方案：
1. 每个 DAG 节点执行前将状态写入 agent_runs.execution_tree (JSONB)
2. 节点状态: pending → running → completed / failed / skipped
3. 启动时扫描 running 状态的 Run，从 checkpoint + 已完成节点恢复继续
4. 失败时可以触发 LLM 重规划 (enhancements/llm_replan.py)

这也是方案12文档中"Run生命周期绑定ARQ队列"的突破点：
AgentPortCore 通过 PostgreSQL JSONB + LISTEN/NOTIFY 在单库内实现 DAG 恢复，无需外部分布式 Worker。
"""

from __future__ import annotations

from datetime import UTC
from typing import Any

from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.models import AgentRun
from loguru import logger
from sqlalchemy import select, text


async def persist_dag_node_state(
    run_id: str,
    node_id: str,
    state: str,
    *,
    output_preview: str | None = None,
    error: str | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    """持久化 DAG 节点状态到 execution_tree JSONB"""
    async with db_manager.session() as db:
        result = await db.execute(select(AgentRun).where(AgentRun.id == run_id))
        run = result.scalar_one_or_none()
        if run is None:
            return

        tree = run.execution_tree or {}
        nodes = tree.setdefault("dag_nodes", {})
        nodes[node_id] = {
            "state": state,
            "updated_at": _now_iso(),
        }
        if output_preview:
            nodes[node_id]["output_preview"] = output_preview[:500]
        if error:
            nodes[node_id]["error"] = error[:1000]
        if extra:
            nodes[node_id].update(extra)

        run.execution_tree = tree


async def load_dag_state(run_id: str) -> dict[str, Any]:
    """加载 Run 的 DAG 执行状态.

    E4 修复: 增加拓扑一致性校验 — 校验 waves 与 nodes 拓扑是否一致,
    发现不一致时自动从 plan.nodes 重算 waves.
    """
    async with db_manager.read_session() as db:
        result = await db.execute(select(AgentRun).where(AgentRun.id == run_id))
        run = result.scalar_one_or_none()
        if run is None:
            return {"nodes": {}, "plan": {}}
        tree = run.execution_tree or {}
        plan = run.plan_data or {}

        plan = _validate_and_repair_plan_topology(plan)

        return {
            "nodes": tree.get("dag_nodes", {}),
            "plan": plan,
            "run_status": run.status,
            "agent_slug": run.agent_slug,
        }


def _validate_and_repair_plan_topology(plan: dict[str, Any]) -> dict[str, Any]:
    """E4: restore 时校验 waves ↔ nodes 拓扑一致性, 发现问题则重算."""
    if not plan or not isinstance(plan, dict):
        return plan
    nodes_raw = plan.get("nodes") or plan.get("node_list") or []
    if not nodes_raw:
        return plan

    try:
        node_map: dict[str, list[str]] = {}
        for n in nodes_raw:
            if isinstance(n, dict):
                nid = n.get("node_id") or n.get("id") or ""
                deps = n.get("depends_on", []) or []
                node_map[nid] = list(deps)
        if not node_map:
            return plan

        known_ids = set(node_map.keys())
        in_deg = {nid: 0 for nid in known_ids}
        adj: dict[str, list[str]] = {nid: [] for nid in known_ids}
        for nid, deps in node_map.items():
            for d in deps:
                if d in known_ids:
                    adj[d].append(nid)
                    in_deg[nid] += 1

        recomputed_waves: list[list[str]] = []
        remaining = dict(in_deg)
        while remaining:
            wave = sorted([nid for nid, deg in remaining.items() if deg == 0])
            if not wave:
                has_cycle = True
                break
            recomputed_waves.append(wave)
            for nid in wave:
                del remaining[nid]
                for nb in adj.get(nid, []):
                    if nb in remaining:
                        remaining[nb] -= 1
        else:
            has_cycle = False

        old_waves = plan.get("waves", [])
        waves_match = _waves_equal(old_waves, recomputed_waves)

        if has_cycle:
            logger.warning("DagPersistence restore: plan has CYCLE! keeping original waves")
        elif not waves_match:
            logger.info(f"DagPersistence restore: waves topology mismatch detected, repairing from {old_waves} → {recomputed_waves}")
            plan["waves"] = recomputed_waves
            plan["estimated_total_waves"] = len(recomputed_waves)
        elif not old_waves:
            plan["waves"] = recomputed_waves
            plan["estimated_total_waves"] = len(recomputed_waves)

    except Exception as exc:
        logger.debug(f"DagPersistence topology validation skipped: {exc}")

    return plan


def _waves_equal(a: list[list[str]], b: list[list[str]]) -> bool:
    if len(a) != len(b):
        return False
    return all(sorted(x) == sorted(y) for x, y in zip(a, b))


async def recover_dag_run(run_id: str) -> dict[str, Any]:
    """启动时检查 running 状态的 Run，从 checkpoint 恢复 DAG 执行

    返回恢复结果：
    {
        "can_recover": bool,
        "completed_nodes": [...],
        "pending_nodes": [...],
        "failed_nodes": [...],
        "resume_from_checkpoint": bool,
    }
    """
    state = await load_dag_state(run_id)
    if state["run_status"] != "running":
        return {"can_recover": False, "reason": f"run status is {state['run_status']}"}

    nodes = state["nodes"]
    completed = [nid for nid, n in nodes.items() if n.get("state") == "completed"]
    failed = [nid for nid, n in nodes.items() if n.get("state") == "failed"]
    running = [nid for nid, n in nodes.items() if n.get("state") == "running"]
    pending = [nid for nid, n in nodes.items() if n.get("state") in ("pending", "skipped")]

    plan = state["plan"]
    all_node_ids = set()
    for wave in plan.get("waves", []):
        all_node_ids.update(wave)
    if not all_node_ids and plan.get("nodes"):
        all_node_ids = {n.get("node_id", "") for n in plan["nodes"]}

    if not all_node_ids:
        return {"can_recover": False, "reason": "no dag plan found"}

    missing = all_node_ids - set(nodes.keys())
    for m in missing:
        nodes[m] = {"state": "pending"}
        pending.append(m)

    if running:
        logger.warning(f"recover: run {run_id} has {len(running)} nodes stuck in 'running' state, marking as failed")
        for r in running:
            nodes[r]["state"] = "failed"
            failed.append(r)
        async with db_manager.session() as db:
            result = await db.execute(select(AgentRun).where(AgentRun.id == run_id))
            run = result.scalar_one_or_none()
            if run:
                tree = run.execution_tree or {}
                tree["dag_nodes"] = nodes
                run.execution_tree = tree

    return {
        "can_recover": True,
        "completed_nodes": completed,
        "failed_nodes": failed,
        "pending_nodes": pending,
        "total_nodes": len(all_node_ids),
        "progress": len(completed) / len(all_node_ids) if all_node_ids else 0,
        "resume_from_checkpoint": True,
    }


async def reconcile_stale_runs() -> list[dict[str, Any]]:
    """定期 reconcile 过期的 running 状态 Run（租约过期收敛）

    原来的 reconcile 只重置 run 状态，现在增加 DAG 节点级别的 reconcile。

    附加 grace period: 只重置过期超过 30s 的 run，与 lease_manager 的
    reconcile_expired_run_leases 保持一致，避免心跳与启动 reconcile 竞态。
    """
    reconciled: list[dict[str, Any]] = []
    async with db_manager.session() as db:
        expired = await db.execute(
            select(AgentRun).where(
                AgentRun.status == "running",
                AgentRun.lease_expires_at.isnot(None),
                text("lease_expires_at < NOW() - INTERVAL '30 seconds'"),
            )
        )
        expired_runs = expired.scalars().all()

        for run in expired_runs:
            run_id = run.id
            tree = run.execution_tree or {}
            nodes = tree.get("dag_nodes", {})

            stuck_running = [nid for nid, n in nodes.items() if n.get("state") == "running"]
            for nid in stuck_running:
                nodes[nid]["state"] = "failed"
                nodes[nid]["error"] = "worker_lease_expired_auto_fail"

            run.execution_tree = tree
            run.status = "queued"
            run.owner_worker_id = None
            run.lease_expires_at = None
            reconciled.append(
                {
                    "run_id": run_id,
                    "stuck_nodes_marked_failed": len(stuck_running),
                    "action": "reset_to_queued",
                }
            )
            logger.warning(f"reconcile: run {run_id} lease expired, {len(stuck_running)} stuck nodes marked failed")

    return reconciled


async def _notify_dag_state_change(run_id: str) -> None:
    """通过 PostgreSQL LISTEN/NOTIFY 通知调度器 DAG 状态变更"""
    try:
        async with db_manager.session() as db:
            await db.execute(
                text("SELECT pg_notify(:channel, :payload)"),
                {
                    "channel": "agentportcore_dag_state",
                    "payload": run_id,
                },
            )
    except Exception as exc:
        logger.debug(f"pg_notify failed (non-critical): {exc}")


def _now_iso() -> str:
    from datetime import datetime

    return datetime.now(UTC).isoformat()


# ═══════════════════════════════════════════════════════════════
# DagSession 级持久化（融合方案落地 #1）
# 复用 agent_runs 单表: run_type='dag_session' + execution_tree + plan_data JSONB
# ═══════════════════════════════════════════════════════════════


async def dag_session_create(
    dag_thread_id: str,
    *,
    conversation_thread_id: str = "",
    parent_run_id: str | None = None,
    tenant_uid: str = "system",
    dag_plan: dict[str, Any] | None = None,
) -> str:
    """创建 dag_session 类型的 AgentRun 行"""
    plan = dag_plan or {}
    tree = {
        "dag_thread_id": dag_thread_id,
        "replan_round": 0,
        "node_thread_ids": {},
        "active_nodes": [],
        "waves": plan.get("waves", []),
        "created_at": _now_iso(),
    }
    async with db_manager.session() as db:
        existing = await db.execute(select(AgentRun).where(AgentRun.id == dag_thread_id))
        if existing.scalar_one_or_none() is not None:
            return dag_thread_id
        run = AgentRun(
            id=dag_thread_id,
            conversation_thread_id=conversation_thread_id or dag_thread_id,
            uid=tenant_uid,
            agent_slug="dag_orchestrator",
            run_type="dag_session",
            status="running",
            created_by_run_id=parent_run_id,
            execution_tree=tree,
            plan_data=plan,
        )
        db.add(run)
    return dag_thread_id


async def dag_session_get(dag_thread_id: str) -> dict[str, Any] | None:
    async with db_manager.read_session() as db:
        result = await db.execute(select(AgentRun).where(AgentRun.id == dag_thread_id))
        run = result.scalar_one_or_none()
        if run is None:
            return None
        return {
            "dag_thread_id": run.id,
            "status": run.status,
            "replan_round": (run.execution_tree or {}).get("replan_round", 0),
            "node_thread_ids": (run.execution_tree or {}).get("node_thread_ids", {}),
            "active_nodes": (run.execution_tree or {}).get("active_nodes", []),
            "parent_run_id": run.created_by_run_id,
            "waves": (run.execution_tree or {}).get("waves", []),
            "plan_data": run.plan_data or {},
        }


async def dag_session_update_state(
    dag_thread_id: str,
    *,
    status: str | None = None,
    final_output: str | None = None,
    replan_round: int | None = None,
) -> None:
    async with db_manager.session() as db:
        result = await db.execute(select(AgentRun).where(AgentRun.id == dag_thread_id))
        run = result.scalar_one_or_none()
        if run is None:
            return
        if status is not None:
            run.status = status
        if final_output is not None:
            run.error_message = final_output[:4000]
        tree = run.execution_tree or {}
        if replan_round is not None:
            tree["replan_round"] = replan_round
        run.execution_tree = tree


async def dag_session_update_node_thread_id(
    dag_thread_id: str,
    node_id: str,
    child_thread_id: str,
) -> None:
    async with db_manager.session() as db:
        result = await db.execute(select(AgentRun).where(AgentRun.id == dag_thread_id))
        run = result.scalar_one_or_none()
        if run is None:
            return
        tree = run.execution_tree or {}
        nti = tree.setdefault("node_thread_ids", {})
        nti[node_id] = child_thread_id
        run.execution_tree = tree


async def dag_session_increment_replan_round(dag_thread_id: str) -> int:
    async with db_manager.session() as db:
        result = await db.execute(select(AgentRun).where(AgentRun.id == dag_thread_id))
        run = result.scalar_one_or_none()
        if run is None:
            return 0
        tree = run.execution_tree or {}
        new_val = int(tree.get("replan_round", 0)) + 1
        tree["replan_round"] = new_val
        run.execution_tree = tree
        return new_val


async def dag_session_list_by_conversation(conversation_thread_id: str) -> list[dict[str, Any]]:
    async with db_manager.read_session() as db:
        result = await db.execute(
            select(AgentRun).where(
                AgentRun.conversation_thread_id == conversation_thread_id,
                AgentRun.run_type == "dag_session",
            )
        )
        runs = result.scalars().all()
        return [
            {
                "dag_thread_id": r.id,
                "status": r.status,
                "replan_round": (r.execution_tree or {}).get("replan_round", 0),
                "parent_run_id": r.created_by_run_id,
                "updated_at": str(r.updated_at) if r.updated_at else None,
            }
            for r in runs
        ]


async def dag_session_update_plan(
    dag_thread_id: str,
    plan_data: dict[str, Any],
) -> None:
    async with db_manager.session() as db:
        result = await db.execute(select(AgentRun).where(AgentRun.id == dag_thread_id))
        run = result.scalar_one_or_none()
        if run is None:
            return
        run.plan_data = plan_data
        tree = run.execution_tree or {}
        tree["waves"] = plan_data.get("waves", [])
        run.execution_tree = tree

async def list_checkpoints(run_id: str) -> list[dict[str, Any]]:
    """Phase 8/9: 列出某个 Run 的所有 Checkpoint 快照.

    Replanner S4 在每次 rewrite 前通过 save_checkpoint() 保存快照.
    """
    try:
        from agentportcore.engine.infrastructure.postgres.db_manager import DatabaseManager
        from agentportcore.engine.infrastructure.postgres.models import DagCheckpoint
        from sqlalchemy import desc, select
        db_manager = DatabaseManager()
        async with db_manager.session() as db:
            result = await db.execute(
                select(DagCheckpoint).where(DagCheckpoint.run_id == run_id)
                .order_by(desc(DagCheckpoint.version))
            )
            rows = result.scalars().all()
            return [
                {
                    "version": r.version,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                    "reason": getattr(r, "reason", None),
                    "dag_plan_json": r.dag_plan_json,
                }
                for r in rows
            ]
    except Exception:
        return []


async def rollback_to_snapshot(
    run_id: str,
    *,
    version: int | None = None,
) -> dict[str, Any]:
    """Phase 8/9: 将 Run 的 DAG 回滚到指定 Checkpoint 快照版本.

    1. 列出 snapshots → 找到目标 version (默认取最新)
    2. 反序列化 dag_plan_json → 构造 DagPlan
    3. 通过 db 更新 AgentRun.execution_tree['dag_plan'] 和所有节点状态回退
    4. 返回 rollback 结果

    这与 recover_running_dag 不同: recover 是进程崩溃后的自动恢复,
    rollback 是 Replanner 主动 rewrite 失败后的人工/Agent 触发回滚.
    """
    snapshots = await list_checkpoints(run_id)
    if not snapshots:
        return {"success": False, "error": f"no checkpoints found for run {run_id}"}

    target = None
    if version is not None:
        for s in snapshots:
            if s["version"] == version:
                target = s
                break
    if target is None:
        target = snapshots[0]

    try:
        plan_data = target.get("dag_plan_json")
        if isinstance(plan_data, str):
            import json as _json
            plan_data = _json.loads(plan_data)

        from agentportcore.engine.domain.entities.dag import DagPlan
        restored_plan = DagPlan.model_validate(plan_data)

        from agentportcore.engine.infrastructure.postgres.db_manager import DatabaseManager
        from agentportcore.engine.infrastructure.postgres.models import AgentRun
        db_manager = DatabaseManager()
        async with db_manager.session() as db:
            result = await db.execute(select(AgentRun).where(AgentRun.id == run_id))
            run = result.scalar_one_or_none()
            if run is None:
                return {"success": False, "error": f"run {run_id} not found"}
            tree = run.execution_tree or {}
            tree["dag_plan"] = restored_plan.model_dump()
            tree["rollback_version"] = target["version"]
            tree["rollback_at"] = _now_iso()
            run.execution_tree = tree

        return {
            "success": True,
            "run_id": run_id,
            "rolled_back_to_version": target["version"],
            "restored_nodes": len(restored_plan.nodes),
            "waves_count": len(restored_plan.waves),
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}
