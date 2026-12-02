from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from agentportcore.engine.agents.base import SubAgentDepthExceeded


class CollaborationState(StrEnum):
    INIT = "init"
    DISCOVERY = "discovery"
    PROPOSAL = "proposal"
    DEBATE = "debate"
    CONSENSUS = "consensus"
    EXECUTION = "execution"
    COMPLETED = "completed"
    FAILED = "failed"


ALLOWED_TRANSITIONS: dict[CollaborationState, set[CollaborationState]] = {
    CollaborationState.INIT: {CollaborationState.DISCOVERY, CollaborationState.FAILED},
    CollaborationState.DISCOVERY: {CollaborationState.PROPOSAL, CollaborationState.FAILED},
    CollaborationState.PROPOSAL: {CollaborationState.DEBATE, CollaborationState.CONSENSUS, CollaborationState.FAILED},
    CollaborationState.DEBATE: {CollaborationState.DEBATE, CollaborationState.CONSENSUS, CollaborationState.FAILED},
    CollaborationState.CONSENSUS: {CollaborationState.EXECUTION, CollaborationState.FAILED},
    CollaborationState.EXECUTION: {CollaborationState.COMPLETED, CollaborationState.FAILED},
    CollaborationState.COMPLETED: set(),
    CollaborationState.FAILED: set(),
}


@dataclass
class BoundedCollaborationConfig:
    max_collaborators: int = 3
    max_debate_rounds: int = 5
    consensus_threshold: float = 0.6
    min_collaborators_for_consensus: int = 2
    role_weights: dict[str, float] = field(
        default_factory=lambda: {
            "proposer": 1.0,
            "reviewer": 1.5,
            "executor": 1.0,
            "verifier": 2.0,
            "coordinator": 1.0,
        }
    )


@dataclass
class BoundedCollaborator:
    agent_slug: str
    role: str = "proposer"
    weight: float = 1.0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class BoundedCollaborationResult:
    agent_slug: str
    role: str
    proposal: str
    confidence: float = 0.5
    votes_for: float = 0.0
    votes_against: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class BoundedCollaborationOrchestrator:
    config: BoundedCollaborationConfig = field(default_factory=BoundedCollaborationConfig)
    collaborators: list[BoundedCollaborator] = field(default_factory=list)
    proposals: list[BoundedCollaborationResult] = field(default_factory=list)
    state: CollaborationState = CollaborationState.INIT
    debate_round: int = 0
    history: list[dict[str, Any]] = field(default_factory=list)

    @property
    def total_weight(self) -> float:
        return sum(c.weight for c in self.collaborators)

    def add_collaborator(
        self,
        agent_slug: str,
        role: str = "proposer",
        weight: float | None = None,
        *,
        current_subagent_depth: int | None = None,
    ) -> None:
        if self.state != CollaborationState.INIT:
            raise ValueError(f"只能在 INIT 状态添加协作者，当前状态: {self.state}")
        if len(self.collaborators) >= self.config.max_collaborators:
            raise ValueError(f"协作者数量已达上限 {self.config.max_collaborators}（当前 {len(self.collaborators)}）")
        if weight is None:
            weight = self.config.role_weights.get(role, 1.0)
        self.collaborators.append(BoundedCollaborator(agent_slug=agent_slug, role=role, weight=weight))

        if current_subagent_depth is not None:
            try:
                from agentportcore.engine.agents.registry import agent_registry
                manifests = getattr(agent_registry, "_manifests", {}) or {}
                mf = manifests.get(agent_slug)
                allowed = getattr(mf, "max_subagent_depth", 0) if mf else 0
                if allowed and current_subagent_depth > allowed:
                    from agentportcore.engine.agents.base import SubAgentDepthExceeded
                    self.collaborators.pop()
                    raise SubAgentDepthExceeded(
                        f"subagent depth {current_subagent_depth} exceeds max_subagent_depth={allowed}"
                    )
            except SubAgentDepthExceeded:
                self.collaborators.pop()
                raise
            except Exception:
                pass

    def transition_to(self, new_state: CollaborationState, metadata: dict[str, Any] | None = None) -> bool:
        if new_state not in ALLOWED_TRANSITIONS[self.state]:
            return False
        prev = self.state
        self.state = new_state
        entry: dict[str, Any] = {"from": prev.value, "to": new_state.value, "round": self.debate_round}
        if metadata:
            entry["metadata"] = metadata
        self.history.append(entry)
        if new_state == CollaborationState.DEBATE:
            self.debate_round += 1
        return True

    def compute_consensus(self) -> float:
        if not self.collaborators or not self.proposals:
            return 0.0
        max_support = max((p.votes_for for p in self.proposals), default=0.0)
        if self.total_weight == 0:
            return 0.0
        return max_support / self.total_weight

    def has_consensus(self) -> bool:
        if len(self.collaborators) < self.config.min_collaborators_for_consensus:
            return False
        if self.debate_round > self.config.max_debate_rounds:
            return False
        return self.compute_consensus() >= self.config.consensus_threshold

    def best_proposal(self) -> BoundedCollaborationResult | None:
        if not self.proposals:
            return None
        return max(self.proposals, key=lambda p: p.votes_for)

    def get_collaborator(self, agent_slug: str) -> BoundedCollaborator | None:
        for c in self.collaborators:
            if c.agent_slug == agent_slug:
                return c
        return None
