from __future__ import annotations

from agentportcore.engine.domain.ports.dag_state import DAGStateRepositoryPort


class PostgresDAGStateRepository(DAGStateRepositoryPort):
    async def persist_node_state(
        self,
        run_id: str,
        node_id: str,
        status: str,
        *,
        output_preview: str | None = None,
        error: str | None = None,
    ) -> None:
        from agentportcore.engine.infrastructure.postgres.dag_persistence import persist_dag_node_state

        await persist_dag_node_state(
            run_id,
            node_id,
            status,
            output_preview=output_preview,
            error=error,
        )
