from __future__ import annotations

import logging
from typing import TYPE_CHECKING


def _get_dag_plan_builder():
    from agenthexcore.engine.domain.services.dag_plan_builder import DagPlanBuilder

    return DagPlanBuilder()


if TYPE_CHECKING:
    from agenthexcore.engine.domain.entities.dag import DagSession


class DagExecutor:
    def __init__(self, dag_plan_builder=None, logger: logging.Logger | None = None) -> None:
        self._builder = dag_plan_builder or _get_dag_plan_builder()
        self._completed: set[str] = set()
        self._logger = logger or logging.getLogger(__name__)

    def current_wave(self, dag_session: DagSession) -> list[str]:
        ready: list[str] = []
        node_map = {n.node_id: n for n in dag_session.dag_plan.nodes}
        for node_id in sorted(self._pending(dag_session)):
            node = node_map[node_id]
            if all(dep in self._completed for dep in node.depends_on):
                ready.append(node_id)
        return ready

    def _pending(self, dag_session: DagSession) -> set[str]:
        return {n.node_id for n in dag_session.dag_plan.nodes} - self._completed

    def mark_completed(self, node_id: str) -> None:
        self._completed.add(node_id)

    def mark_failed(self, node_id: str, dag_session: DagSession) -> None:
        dag_session.status = "dag_failed"

    async def execute_wave(self, dag_session: DagSession, wave_node_ids: list[str], run_factory) -> list[dict | None]:
        results: list[dict | None] = []
        for node_id in wave_node_ids:
            node_map = {n.node_id: n for n in dag_session.dag_plan.nodes}
            node = node_map[node_id]
            thread_id = dag_session.node_thread_ids.get(node_id, f"{dag_session.dag_thread_id}_{node_id}")
            dag_session.node_thread_ids[node_id] = thread_id
            dag_session.status = "dag_running"
            try:
                run = await run_factory(
                    agent_slug=node.agent_slug,
                    conversation_thread_id=thread_id,
                    parent_description=node.description,
                    parent_run_result=self._parent_results(node, dag_session),
                )
                results.append(run)
                self._completed.add(node_id)
            except Exception as e:
                self._logger.error("DagExecutor wave error node=%s: %s", node_id, e)
                results.append(None)
                dag_session.status = "dag_failed"
        return results

    def _parent_results(self, node, dag_session: DagSession) -> dict:
        return {dep_id: dag_session.dag_plan.nodes[0].result for dep_id in node.depends_on if dep_id in self._completed}


__all__ = ["DagExecutor"]
