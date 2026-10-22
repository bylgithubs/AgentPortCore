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
