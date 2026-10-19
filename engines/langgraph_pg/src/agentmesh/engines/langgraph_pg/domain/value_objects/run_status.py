from __future__ import annotations

from dataclasses import dataclass

from agentmesh.engines.langgraph_pg.domain.entities.run import RunStatus


@dataclass
class RunStatusInfo:
    run_id: str
    status: RunStatus
    error_type: str | None = None
    error_message: str | None = None

    @property
    def is_terminal(self) -> bool:
        return self.status in (
            RunStatus.COMPLETED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
            RunStatus.INTERRUPTED,
        )
