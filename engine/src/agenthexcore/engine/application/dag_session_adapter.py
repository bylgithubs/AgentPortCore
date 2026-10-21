from __future__ import annotations

from agenthexcore.contracts.dag_session import DagSessionPort
from agenthexcore.engine.domain.entities.dag import DagPlan, DagSession
from agenthexcore.engine.domain.value_objects.agent_capability import ComplexityLevel


def _get_dag_plan_builder():
    from agenthexcore.engine.domain.dynamic.services.dag_plan_builder import DagPlanBuilder

    return DagPlanBuilder()


def _make_build_plan_input(query: str, primary_agent: str, plan_type: str, complexity_level):
    from agenthexcore.engine.domain.dynamic.services.dag_plan_builder import BuildPlanInput

    return BuildPlanInput(
        query=query,
        primary_agent=primary_agent,
        plan_type=plan_type,
        complexity_level=complexity_level,
    )


class DagSessionAdapter(DagSessionPort):
    def __init__(self, plan_builder=None) -> None:
        self._builder = plan_builder or _get_dag_plan_builder()
        self._sessions: dict[str, DagSession] = {}

    async def create_session(self, dag_thread_id: str, plan_data: dict) -> str:
        if isinstance(plan_data, DagPlan):
            plan = plan_data
        else:
            plan = self._builder.build(
                _make_build_plan_input(
                    query=plan_data.get("query", ""),
                    primary_agent=plan_data.get("primary_agent", "primary"),
                    plan_type=plan_data.get("plan_type", "dag"),
                    complexity_level=ComplexityLevel(plan_data.get("complexity_level", "L2")),
                )
            )
        self._sessions[dag_thread_id] = DagSession(dag_thread_id=dag_thread_id, dag_plan=plan)
        return dag_thread_id

    async def get_session(self, dag_thread_id: str) -> dict | None:
        session = self._sessions.get(dag_thread_id)
        if session is None:
            return None
        return {
            "dag_thread_id": session.dag_thread_id,
            "status": session.status,
            "node_thread_ids": session.node_thread_ids,
            "node_count": session.dag_plan.node_count,
            "waves": session.dag_plan.waves,
        }

    async def update_node_result(self, dag_thread_id: str, node_id: str, result: dict) -> None:
        session = self._sessions.get(dag_thread_id)
        if session is None:
            return
        for node in session.dag_plan.nodes:
            if node.node_id == node_id:
                node.status = "completed"
                node.result = result
                break

    async def mark_node_failed(self, dag_thread_id: str, node_id: str, error: str) -> None:
        session = self._sessions.get(dag_thread_id)
        if session is None:
            return
        for node in session.dag_plan.nodes:
            if node.node_id == node_id:
                node.status = "failed"
                node.error = error
                break
        session.status = "dag_failed"

    async def mark_complete(self, dag_thread_id: str, final_output: str | None = None) -> None:
        session = self._sessions.get(dag_thread_id)
        if session is None:
            return
        session.status = "dag_completed"
        session.final_output = final_output

    async def list_by_thread(self, conversation_thread_id: str) -> list[dict]:
        results: list[dict] = []
        for tid, session in self._sessions.items():
            if conversation_thread_id in tid or any(
                conversation_thread_id in nid for nid in session.node_thread_ids.values()
            ):
                results.append({"dag_thread_id": tid, "status": session.status})
        return results
