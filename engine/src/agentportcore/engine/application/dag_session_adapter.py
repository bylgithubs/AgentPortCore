from __future__ import annotations

import asyncio
import json
import logging
import threading
from typing import Any

from agentportcore.contracts.dag_session import DagSessionPort
from agentportcore.engine.application import deps
from agentportcore.engine.domain.entities.dag import DagPlan, DagSession
from agentportcore.engine.domain.value_objects.agent_capability import ComplexityLevel

logger = logging.getLogger(__name__)


def _dag_plan_to_dict(plan: DagPlan | dict) -> dict[str, Any]:
    if isinstance(plan, dict):
        return plan
    return {
        "plan_type": plan.plan_type.value,
        "waves": plan.waves,
        "nodes": [
            {
                "node_id": n.node_id,
                "agent_slug": n.agent_slug,
                "depends_on": n.depends_on,
                "execution_mode": getattr(n.execution_mode, "value", "collaborative"),
                "priority": n.priority,
                "thread_id": n.thread_id,
                "status": n.status,
            }
            for n in plan.nodes
        ],
    }


class DagSessionAdapter(DagSessionPort):
    """DagSession 持久化 facade — 优先 Postgres agent_runs 单表，fallback 内存 dict.

    融合方案落地 #1: DagSession 持久化 Repository.
    """

    MAX_MEMORY_TTL_SECONDS = 1800.0

    _cleanup_task: asyncio.Task | None = None
    _cleanup_started: bool = False
    _cleanup_lock = threading.Lock()

    def __init__(self, plan_builder=None, *, force_memory: bool = False) -> None:
        import asyncio as _asyncio
        import time as _t
        self._builder = plan_builder or deps.get_dag_plan_builder()
        self._sessions: dict[str, DagSession] = {}
        self._session_ts: dict[str, float] = {}
        self._force_memory = force_memory
        self._pg_available = False if force_memory else None
        self._memory_created_at = _t.time()
        with DagSessionAdapter._cleanup_lock:
            if not DagSessionAdapter._cleanup_started and (DagSessionAdapter._cleanup_task is None or DagSessionAdapter._cleanup_task.done()):
                try:
                    DagSessionAdapter._cleanup_task = _asyncio.create_task(self._scheduled_cleanup())
                    DagSessionAdapter._cleanup_started = True
                except Exception:
                    pass

    def _touch_ts(self, tid: str) -> None:
        import time as _t
        self._session_ts[tid] = _t.time()

    def _cleanup_expired(self) -> None:
        import time as _t
        now = _t.time()
        expired = [t for t, ts in self._session_ts.items() if now - ts > self.MAX_MEMORY_TTL_SECONDS]
        for t in expired:
            self._sessions.pop(t, None)
            self._session_ts.pop(t, None)

    async def _scheduled_cleanup(self) -> None:
        import asyncio as _asyncio
        while True:
            await _asyncio.sleep(max(60.0, self.MAX_MEMORY_TTL_SECONDS / 5))
            try:
                self._cleanup_expired()
            except Exception:
                pass

    def shutdown_cleanup(self) -> None:
        """FastAPI lifespan shutdown 时 cancel _cleanup_task."""
        import asyncio as _asyncio
        with DagSessionAdapter._cleanup_lock:
            task = DagSessionAdapter._cleanup_task
            if task and not task.done():
                task.cancel()
                try:
                    _asyncio.get_event_loop().run_until_complete(task)
                except (_asyncio.CancelledError, RuntimeError):
                    pass
            DagSessionAdapter._cleanup_task = None
            DagSessionAdapter._cleanup_started = False


    def _check_pg(self) -> bool:
        if self._pg_available is not None:
            return self._pg_available
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager

            self._pg_available = db_manager.is_postgres()
        except Exception:
            self._pg_available = False
        return self._pg_available

    async def create_session(self, dag_thread_id: str, plan_data: dict | Any) -> str:
        if isinstance(plan_data, DagPlan):
            plan = plan_data
        else:
            plan = self._builder.build(
                deps.make_build_plan_input(
                    query=plan_data.get("query", ""),
                    primary_agent=plan_data.get("primary_agent", "primary"),
                    plan_type=plan_data.get("plan_type", "dag"),
                    complexity_level=ComplexityLevel(plan_data.get("complexity_level", "L2")),
                )
            )
        self._sessions[dag_thread_id] = DagSession(dag_thread_id=dag_thread_id, dag_plan=plan)

        if self._check_pg():
            try:
                from agentportcore.engine.infrastructure.postgres.dag_persistence import dag_session_create

                await dag_session_create(
                    dag_thread_id,
                    conversation_thread_id=dag_thread_id,
                    dag_plan=_dag_plan_to_dict(plan),
                )
            except Exception as exc:
                logger.debug(f"dag_session_create pg fallback to memory: {exc}")
                self._pg_available = False

        return dag_thread_id

    async def get_session(self, dag_thread_id: str) -> dict | None:
        if self._check_pg():
            try:
                from agentportcore.engine.infrastructure.postgres.dag_persistence import dag_session_get

                pg_data = await dag_session_get(dag_thread_id)
                if pg_data is not None:
                    return pg_data
            except Exception as exc:
                logger.debug(f"dag_session_get pg fallback to memory: {exc}")
                self._pg_available = False

        session = self._sessions.get(dag_thread_id)
        if session is None:
            return None
        return {
            "dag_thread_id": session.dag_thread_id,
            "status": session.status,
            "replan_round": session.replan_round,
            "node_thread_ids": session.node_thread_ids,
            "active_nodes": session.active_nodes,
            "parent_run_id": session.parent_run_id,
            "node_count": session.dag_plan.node_count,
            "waves": session.dag_plan.waves,
        }

    async def update_node_result(self, dag_thread_id: str, node_id: str, result: Any) -> None:
        session = self._sessions.get(dag_thread_id)
        if session is not None:
            for node in session.dag_plan.nodes:
                if node.node_id == node_id:
                    node.status = "completed"
                    node.result = result
                    break

        if self._check_pg():
            try:
                from agentportcore.engine.domain.entities.task_result import task_result_to_text
                from agentportcore.engine.infrastructure.postgres.dag_persistence import persist_dag_node_state

                result_preview = task_result_to_text(result)[:500] if result else None
                await persist_dag_node_state(
                    run_id=dag_thread_id,
                    node_id=node_id,
                    state="completed",
                    extra={"result_preview": result_preview},
                )
            except Exception:
                pass

    async def mark_node_failed(self, dag_thread_id: str, node_id: str, error: str) -> None:
        session = self._sessions.get(dag_thread_id)
        if session is not None:
            for node in session.dag_plan.nodes:
                if node.node_id == node_id:
                    node.status = "failed"
                    node.error = error
                    break
            session.status = "dag_failed"

        if self._check_pg():
            try:
                from agentportcore.engine.infrastructure.postgres.dag_persistence import persist_dag_node_state

                await persist_dag_node_state(
                    run_id=dag_thread_id,
                    node_id=node_id,
                    state="failed",
                    error=error,
                )
            except Exception:
                pass

    async def mark_complete(self, dag_thread_id: str, final_output: str | None = None) -> None:
        session = self._sessions.get(dag_thread_id)
        if session is not None:
            session.status = "dag_completed"
            session.final_output = final_output

        if self._check_pg():
            try:
                from agentportcore.engine.infrastructure.postgres.dag_persistence import dag_session_update_state

                await dag_session_update_state(
                    dag_thread_id,
                    status="completed",
                    final_output=final_output,
                )
            except Exception:
                pass

    async def list_by_thread(self, conversation_thread_id: str) -> list[dict]:
        if self._check_pg():
            try:
                from agentportcore.engine.infrastructure.postgres.dag_persistence import (
                    dag_session_list_by_conversation,
                )

                pg_list = await dag_session_list_by_conversation(conversation_thread_id)
                if pg_list:
                    return pg_list
            except Exception:
                self._pg_available = False

        results: list[dict] = []
        for tid, session in self._sessions.items():
            if conversation_thread_id in tid or any(
                conversation_thread_id in nid for nid in session.node_thread_ids.values()
            ):
                results.append({"dag_thread_id": tid, "status": session.status})
        return results

    async def increment_replan_round(self, dag_thread_id: str) -> int:
        session = self._sessions.get(dag_thread_id)
        new_val = 0
        if session is not None:
            session.replan_round += 1
            new_val = session.replan_round

        if self._check_pg():
            try:
                from agentportcore.engine.infrastructure.postgres.dag_persistence import (
                    dag_session_increment_replan_round,
                )

                new_val = await dag_session_increment_replan_round(dag_thread_id)
            except Exception:
                pass
        return new_val

    async def update_node_thread_id(
        self, dag_thread_id: str, node_id: str, child_thread_id: str
    ) -> None:
        session = self._sessions.get(dag_thread_id)
        if session is not None:
            session.node_thread_ids[node_id] = child_thread_id

        if self._check_pg():
            try:
                from agentportcore.engine.infrastructure.postgres.dag_persistence import (
                    dag_session_update_node_thread_id,
                )

                await dag_session_update_node_thread_id(dag_thread_id, node_id, child_thread_id)
            except Exception:
                pass
