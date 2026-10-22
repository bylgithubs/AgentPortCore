from __future__ import annotations

from agentportcore.engine.domain.ports.a2a_task_repository import A2ATaskRepositoryPort
from sqlalchemy import select


class PostgresA2ATaskRepository(A2ATaskRepositoryPort):
    def __init__(self) -> None:
        from agentportcore.engine.infrastructure.postgres.database import db_manager

        self._db_manager = db_manager

    async def save(
        self,
        task_id: str,
        status: str,
        *,
        agent_name: str | None = None,
        input_data: dict | None = None,
        output_data: dict | None = None,
        metadata: dict | None = None,
        history: list | None = None,
        run_id: str | None = None,
    ) -> None:
        from agentportcore.engine.infrastructure.postgres.models import A2ATaskRecord

        async with self._db_manager.session() as db:
            record = await db.get(A2ATaskRecord, task_id)
            if record is None:
                record = A2ATaskRecord(
                    id=task_id,
                    status=status,
                    agent_name=agent_name,
                    input_data=input_data,
                    output_data=output_data,
                    metadata=metadata,
                    history=history,
                    run_id=run_id,
                )
                db.add(record)
            else:
                record.status = status
                if output_data is not None:
                    record.output_data = output_data
                if history is not None:
                    record.history = history
                if agent_name:
                    record.agent_name = agent_name
                if run_id:
                    record.run_id = run_id

    async def get(self, task_id: str) -> dict | None:
        from agentportcore.engine.infrastructure.postgres.models import A2ATaskRecord

        async with self._db_manager.read_session() as db:
            record = await db.get(A2ATaskRecord, task_id)
            if record is None:
                return None
            return {
                "id": record.id,
                "status": record.status,
                "agent_name": record.agent_name,
                "input": record.input_data or {},
                "output": record.output_data,
                "metadata": record.metadata or {},
                "history": list(record.history or []),
                "run_id": record.run_id,
            }

    async def find_unfinished(self, terminal_statuses: list[str]) -> list[dict]:
        from agentportcore.engine.infrastructure.postgres.models import A2ATaskRecord

        async with self._db_manager.read_session() as db:
            result = await db.execute(select(A2ATaskRecord).where(A2ATaskRecord.status.notin_(terminal_statuses)))
            unfinished = result.scalars().all()

            out = []
            for record in unfinished:
                out.append(
                    {
                        "id": record.id,
                        "status": record.status,
                        "agent_name": record.agent_name,
                        "input": record.input_data or {},
                        "output": record.output_data,
                        "metadata": record.metadata or {},
                        "history": list(record.history or []),
                        "run_id": record.run_id,
                    }
                )
            return out
