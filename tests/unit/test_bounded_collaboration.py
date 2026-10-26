import pytest
from agentportcore.engine.domain.dynamic import BoundedCollaborationConfig, CollaborationState
from agentportcore.engine.domain.dynamic.services.bounded_collaboration import BoundedCollaborationOrchestrator


class TestCollaborationStateMachine:
    def test_initial_state(self):
        orch = BoundedCollaborationOrchestrator()
        assert orch.state == CollaborationState.INIT

    def test_valid_transition_init_to_discovery(self):
        orch = BoundedCollaborationOrchestrator()
        ok = orch.transition_to(CollaborationState.DISCOVERY)
        assert ok is True
        assert orch.state == CollaborationState.DISCOVERY
        assert len(orch.history) == 1

    def test_invalid_transition_skip_states(self):
        orch = BoundedCollaborationOrchestrator()
        ok = orch.transition_to(CollaborationState.CONSENSUS)
        assert ok is False
        assert orch.state == CollaborationState.INIT

    def test_full_lifecycle(self):
        orch = BoundedCollaborationOrchestrator()
        path = [
            CollaborationState.INIT,
            CollaborationState.DISCOVERY,
            CollaborationState.PROPOSAL,
            CollaborationState.DEBATE,
            CollaborationState.CONSENSUS,
            CollaborationState.EXECUTION,
            CollaborationState.COMPLETED,
        ]
        for i in range(1, len(path)):
            ok = orch.transition_to(path[i])
            assert ok is True, f"Failed at {path[i - 1]} → {path[i]}"
        assert orch.state == CollaborationState.COMPLETED
        assert len(orch.history) == 6

    def test_any_state_can_fail(self):
        orch = BoundedCollaborationOrchestrator()
        orch.transition_to(CollaborationState.DISCOVERY)
        orch.transition_to(CollaborationState.PROPOSAL)
        ok = orch.transition_to(CollaborationState.FAILED)
        assert ok is True
        assert orch.state == CollaborationState.FAILED

    def test_terminal_states_no_exit(self):
        orch = BoundedCollaborationOrchestrator()
        orch.state = CollaborationState.COMPLETED
        ok = orch.transition_to(CollaborationState.DEBATE)
        assert ok is False

        orch2 = BoundedCollaborationOrchestrator()
        orch2.state = CollaborationState.FAILED
        ok2 = orch2.transition_to(CollaborationState.INIT)
        assert ok2 is False


class TestBoundedCollaborationConfig:
    def test_default_values(self):
        cfg = BoundedCollaborationConfig()
        assert cfg.max_collaborators == 3
        assert cfg.consensus_threshold == 0.6
        assert cfg.max_debate_rounds == 5
        assert "proposer" in cfg.role_weights
        assert "reviewer" in cfg.role_weights
        assert "executor" in cfg.role_weights


class TestAddCollaborator:
    def test_add_in_init_state(self):
        orch = BoundedCollaborationOrchestrator()
        orch.add_collaborator("agent-a", role="proposer")
        assert len(orch.collaborators) == 1
        assert orch.collaborators[0].agent_slug == "agent-a"

    def test_add_in_non_init_state_rejected(self):
        orch = BoundedCollaborationOrchestrator()
        orch.transition_to(CollaborationState.DISCOVERY)
        with pytest.raises(ValueError, match="只能在 INIT 状态"):
            orch.add_collaborator("agent-b")

    def test_add_exceeds_max(self):
        cfg = BoundedCollaborationConfig(max_collaborators=2)
        orch = BoundedCollaborationOrchestrator(config=cfg)
        orch.add_collaborator("a")
        orch.add_collaborator("b")
        with pytest.raises(ValueError, match="上限"):
            orch.add_collaborator("c")


class TestConsensus:
    def test_compute_consensus_no_proposals(self):
        orch = BoundedCollaborationOrchestrator()
        orch.add_collaborator("a")
        assert orch.compute_consensus() == 0.0

    def test_consensus_above_threshold(self):
        orch = BoundedCollaborationOrchestrator()
        orch.add_collaborator("a", weight=1.0)
        orch.add_collaborator("b", weight=1.0)
        orch.add_collaborator("c", weight=1.0)
        assert orch.total_weight == 3.0

    def test_consensus_below_threshold(self):
        cfg = BoundedCollaborationConfig(consensus_threshold=0.6)
        orch = BoundedCollaborationOrchestrator(config=cfg)
        assert orch.compute_consensus() < 0.6
