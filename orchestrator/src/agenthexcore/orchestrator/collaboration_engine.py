from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agenthexcore.contracts.collaboration import CollaborationPort


class CollaborationEngine:
    def __init__(self, collaboration: CollaborationPort | None = None, logger: logging.Logger | None = None) -> None:
        self._collaboration = collaboration
        self._initialized = False
        self._logger = logger or logging.getLogger(__name__)

    def bind(self, collaboration: CollaborationPort) -> None:
        self._collaboration = collaboration

    def init(self, collaborator_slugs: list[str], roles: dict[str, str] | None = None) -> None:
        if self._collaboration is None:
            raise RuntimeError("CollaborationEngine: bind a CollaborationPort first")
        self._collaboration.init(collaborator_slugs, roles)
        self._initialized = True
        self._logger.info("CollaborationEngine init: %d collaborators", len(collaborator_slugs))

    async def propose(self, proposals: list[dict[str, str]]) -> None:
        if self._collaboration is None:
            raise RuntimeError("CollaborationEngine not bound")
        await self._collaboration.propose(proposals)

    async def debate(self) -> None:
        if self._collaboration is None:
            raise RuntimeError("CollaborationEngine not bound")
        await self._collaboration.debate()

    async def vote(self, votes: dict[str, float]) -> float:
        if self._collaboration is None:
            raise RuntimeError("CollaborationEngine not bound")
        consensus = await self._collaboration.vote(votes)
        self._logger.info("CollaborationEngine consensus=%.3f", consensus)
        return consensus

    def has_consensus(self) -> bool:
        return self._collaboration is not None and self._collaboration.has_consensus()

    def best_proposal(self):
        return self._collaboration.best_proposal() if self._collaboration else None


__all__ = ["CollaborationEngine"]
