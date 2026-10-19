from __future__ import annotations

from agentmesh.engine.domain.services.bounded_collaboration import (
    BoundedCollaborationConfig,
    BoundedCollaborationOrchestrator,
    BoundedCollaborator,
    CollaborationState,
)
from loguru import logger


class CollaborationEngine:
    def __init__(self, config: BoundedCollaborationConfig | None = None):
        self._config = config or BoundedCollaborationConfig()
        self._orchestrator: BoundedCollaborationOrchestrator | None = None

    def init(self, collaborator_slugs: list[str], roles: dict[str, str] | None = None) -> BoundedCollaborationOrchestrator:
        self._orchestrator = BoundedCollaborationOrchestrator(config=self._config)
        roles = roles or {}
        for slug in collaborator_slugs:
            role = roles.get(slug, "proposer")
            self._orchestrator.add_collaborator(agent_slug=slug, role=role)
        logger.info(f"CollaborationEngine init: {len(self._orchestrator.collaborators)} collaborators")
        return self._orchestrator

    async def propose(self, proposals: list[dict[str, str]]) -> None:
        if self._orchestrator is None:
            raise RuntimeError("CollaborationEngine not initialized")
        self._orchestrator.transition_to(CollaborationState.PROPOSAL)
        for p in proposals:
            self._orchestrator.proposals.append(
                type(self._orchestrator.proposals[0])() if self._orchestrator.proposals else None
            )

    async def debate(self) -> None:
        if self._orchestrator is None:
            raise RuntimeError("CollaborationEngine not initialized")
        self._orchestrator.transition_to(CollaborationState.DEBATE)

    async def vote(self, votes: dict[str, float]) -> float:
        if self._orchestrator is None:
            raise RuntimeError("CollaborationEngine not initialized")
        for p in self._orchestrator.proposals:
            p.votes_for = votes.get(p.agent_slug, 0.0)
            p.votes_against = 0.0
        consensus = self._orchestrator.compute_consensus()
        logger.info(f"CollaborationEngine consensus={consensus:.3f} threshold={self._config.consensus_threshold}")
        return consensus

    def has_consensus(self) -> bool:
        return self._orchestrator is not None and self._orchestrator.has_consensus()

    def best_proposal(self):
        return self._orchestrator.best_proposal() if self._orchestrator else None