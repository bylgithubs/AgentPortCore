from __future__ import annotations

from typing import Any

from agenthexcore.contracts.collaboration import CollaborationPort
from agenthexcore.engine.domain.services.bounded_collaboration import (
    BoundedCollaborationConfig,
    BoundedCollaborationOrchestrator,
    CollaborationState,
)


class BoundedCollaborationAdapter(CollaborationPort):
    def __init__(self, config: BoundedCollaborationConfig | None = None):
        self._config = config or BoundedCollaborationConfig()
        self._orch = BoundedCollaborationOrchestrator(config=self._config)

    def init(self, collaborator_slugs: list[str], roles: dict[str, str] | None = None) -> None:
        roles = roles or {}
        for slug in collaborator_slugs:
            role = roles.get(slug, "proposer")
            self._orch.add_collaborator(agent_slug=slug, role=role)

    async def propose(self, proposals: list[dict[str, Any]]) -> None:
        self._orch.transition_to(CollaborationState.PROPOSAL)
        for _p in proposals:
            result_type = self._orch.proposals[0].__class__ if self._orch.proposals else None
            if result_type is not None:
                self._orch.proposals.append(result_type())

    async def debate(self) -> None:
        self._orch.transition_to(CollaborationState.DEBATE)

    async def vote(self, votes: dict[str, float]) -> float:
        for p in self._orch.proposals:
            p.votes_for = votes.get(p.agent_slug, 0.0)
            p.votes_against = 0.0
        return self._orch.compute_consensus()

    def has_consensus(self) -> bool:
        return self._orch.has_consensus()

    def best_proposal(self):
        return self._orch.best_proposal()
