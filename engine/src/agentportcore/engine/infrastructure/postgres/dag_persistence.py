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
    """加载 Run 的 DAG 执行状态"""
    async with db_manager.read_session() as db:
        result = await db.execute(select(AgentRun).where(AgentRun.id == run_id))
        run = result.scalar_one_or_none()
        if run is None:
            return {"nodes": {}, "plan": {}}
        tree = run.execution_tree or {}
        plan = run.plan_data or {}
        return {
            "nodes": tree.get("dag_nodes", {}),
            "plan": plan,
            "run_status": run.status,
            "agent_slug": run.agent_slug,
        }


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
    """
    reconciled: list[dict[str, Any]] = []
    async with db_manager.session() as db:
        expired = await db.execute(
            select(AgentRun).where(
                AgentRun.status == "running",
                AgentRun.lease_expires_at.isnot(None),
                text("lease_expires_at < NOW()"),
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
