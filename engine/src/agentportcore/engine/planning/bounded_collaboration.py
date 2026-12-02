"""Bounded Collaboration 有界协作状态机.

移植自 AgentOrch BoundedCollaborationOrchestrator，适配 AgentPortCore。

七态状态机:
  INIT → DISCOVERY → PROPOSAL → DEBATE ⇄ CONSENSUS → EXECUTION → COMPLETED/FAILED

核心约束:
  - 最多 max_collaborators 个协作者 (默认 3)
  - 最多 max_debate_rounds 轮辩论 (默认 3, AgentPortCore 收敛版)
  - 共识阈值 consensus_threshold (默认 0.6)
  - 角色加权投票: proposer=1.0, reviewer=1.5, verifier=2.0
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class CollaborationState(str, Enum):
    INIT = "init"
    DISCOVERY = "discovery"
    PROPOSAL = "proposal"
    DEBATE = "debate"
    CONSENSUS = "consensus"
    EXECUTION = "execution"
    COMPLETED = "completed"
    FAILED = "failed"


_ALLOWED_TRANSITIONS: dict[CollaborationState, set[CollaborationState]] = {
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
    max_debate_rounds: int = 3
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
class CollaborationProposal:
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
    proposals: list[CollaborationProposal] = field(default_factory=list)
    state: CollaborationState = CollaborationState.INIT
    debate_round: int = 0
    history: list[dict[str, Any]] = field(default_factory=list)

    @property
    def total_weight(self) -> float:
        return sum(c.weight for c in self.collaborators)

    def add_collaborator(self, agent_slug: str, role: str = "proposer", weight: float | None = None) -> None:
        if self.state != CollaborationState.INIT:
            raise ValueError(f"只能在 INIT 状态添加协作者，当前状态: {self.state}")
        if len(self.collaborators) >= self.config.max_collaborators:
            raise ValueError(f"协作者数量已达上限 {self.config.max_collaborators}")
        if weight is None:
            weight = self.config.role_weights.get(role, 1.0)
        self.collaborators.append(BoundedCollaborator(agent_slug=agent_slug, role=role, weight=weight))

    def transition_to(self, new_state: CollaborationState, metadata: dict[str, Any] | None = None) -> bool:
        if new_state not in _ALLOWED_TRANSITIONS[self.state]:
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

    def submit_proposal(self, agent_slug: str, proposal: str, confidence: float = 0.5) -> CollaborationProposal:
        collab = self.get_collaborator(agent_slug)
        role = collab.role if collab else "proposer"
        p = CollaborationProposal(agent_slug=agent_slug, role=role, proposal=proposal, confidence=confidence)
        self.proposals.append(p)
        return p

    def vote(self, proposal_idx: int, voter_slug: str, approve: bool) -> None:
        if proposal_idx >= len(self.proposals):
            return
        voter = self.get_collaborator(voter_slug)
        weight = voter.weight if voter else 1.0
        p = self.proposals[proposal_idx]
        if approve:
            p.votes_for += weight
        else:
            p.votes_against += weight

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

    def best_proposal(self) -> CollaborationProposal | None:
        if not self.proposals:
            return None
        return max(self.proposals, key=lambda p: p.votes_for)

    def get_collaborator(self, agent_slug: str) -> BoundedCollaborator | None:
        for c in self.collaborators:
            if c.agent_slug == agent_slug:
                return c
        return None

    def is_debate_exhausted(self) -> bool:
        return self.debate_round >= self.config.max_debate_rounds


__all__ = [
    "BoundedCollaborationConfig",
    "BoundedCollaborationOrchestrator",
    "BoundedCollaborator",
    "CollaborationProposal",
    "CollaborationState",
]
