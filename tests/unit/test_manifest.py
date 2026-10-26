import pytest
from agentportcore.engine.domain.stable.services.manifest import ManifestComputer


@pytest.fixture
def computer() -> ManifestComputer:
    return ManifestComputer()


class TestManifestComputer:
    def test_deterministic_fingerprint(self, computer: ManifestComputer) -> None:
        ctx = {"system_prompt": "hello", "tools": [{"name": "search"}]}
        fp1 = computer.compute("agent_a", ctx)
        fp2 = computer.compute("agent_a", ctx)
        assert fp1.fingerprint == fp2.fingerprint

    def test_different_context_different_fingerprint(self, computer: ManifestComputer) -> None:
        fp1 = computer.compute("agent_a", {"system_prompt": "prompt A"})
        fp2 = computer.compute("agent_a", {"system_prompt": "prompt B"})
        assert fp1.fingerprint != fp2.fingerprint

    def test_empty_context(self, computer: ManifestComputer) -> None:
        fp = computer.compute("agent_a", {})
        assert fp.fingerprint
        assert fp.manifest["agent_slug"] == "agent_a"
