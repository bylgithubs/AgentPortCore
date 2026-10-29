from __future__ import annotations

import logging

from agentportcore.engine.domain.ports.dag_state import DAGStateRepositoryPort

logger = logging.getLogger("agentportcore.dag_state")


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

        try:
            await persist_dag_node_state(
                run_id,
                node_id,
                status,
                output_preview=output_preview,
                error=error,
            )
        except Exception as exc:
            logger.debug(
                "dag_state persist skipped (db may be unavailable): run=%s node=%s status=%s err=%s",
                run_id, node_id, status, exc,
            )
