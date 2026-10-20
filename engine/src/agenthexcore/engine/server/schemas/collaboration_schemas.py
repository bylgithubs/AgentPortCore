from __future__ import annotations

from pydantic import BaseModel


class CollaboratorSchema(BaseModel):
    agent_slug: str
    role: str = "proposer"
    weight: float | None = None


class BoundedCollaborationConfigSchema(BaseModel):
    max_collaborators: int = 3
    max_debate_rounds: int = 5
    consensus_threshold: float = 0.6
    min_collaborators_for_consensus: int = 2


class CollaborationStartRequest(BaseModel):
    task: str
    collaborators: list[CollaboratorSchema]
    config: BoundedCollaborationConfigSchema | None = None


class CollaborationStartResponse(BaseModel):
    collaboration_id: str
    state: str = "init"
    collaborator_count: int = 0


class CollaborationStateResponse(BaseModel):
    collaboration_id: str
    state: str
    debate_round: int
    consensus: float
    has_consensus: bool
    best_proposal: str | None = None
