"""Phase 11-17 完整链路端到端: Settings 灰度 + SupervisorLoop + run_executor + SSE."""
from __future__ import annotations

from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_SRC_ROOT = _PROJECT_ROOT / "src"


class TestPhase11_17SettingsGrayScale:
    def test_all_switches_toggleable(self):
        from agentportcore.engine.config.settings import Settings
        s = Settings()
        for attr, val in [("enable_supervisor_loop", True),
                          ("supervisor_llm_decision_enabled", True),
                          ("federation_circuit_v2_enabled", True),
                          ("enable_dynamic_execution_mode", True),
                          ("enable_dynamic_mode_llm", True),
                          ("enable_causal_graph", True),
                          ("enable_delta_checkpoint", True)]:
            setattr(s, attr, val)
            assert getattr(s, attr) is True
            setattr(s, attr, False)
            assert getattr(s, attr) is False

    def test_default_safe_disabled(self):
        from agentportcore.engine.config.settings import get_settings
        s = get_settings()
        for attr in ["federation_circuit_v2_enabled", "enable_causal_graph",
                     "enable_delta_checkpoint", "enable_dynamic_execution_mode",
                     "supervisor_llm_decision_enabled"]:
            assert getattr(s, attr) is False, attr


class TestRunExecutorPhase11Integration:
    def test_phase11_gate_in_run_executor(self):
        target = _SRC_ROOT / "agentportcore/engine/application/use_cases/run_executor.py"
        with open(target) as f:
            content = f.read()
        assert "enable_supervisor_loop" in content
        assert "run_supervisor_loop" in content
        assert "phase11_supervisor_final_plan" in content


class TestSupervisorStreamEndpoint:
    def test_stream_endpoint_in_openapi(self):
        from fastapi.testclient import TestClient
        from agentportcore.engine.server.main import app
        with TestClient(app) as client:
            paths = client.get("/openapi.json").json().get("paths", {})
            assert "/v1/supervisor/loop/stream" in paths
            assert "get" in paths["/v1/supervisor/loop/stream"]

    def test_stream_endpoint_responds(self):
        from fastapi.testclient import TestClient
        from agentportcore.engine.server.main import app
        with TestClient(app) as client:
            with client.stream("GET", "/v1/supervisor/loop/stream?run_id=test-stream-001") as resp:
                assert resp.status_code == 200
                assert resp.status_code < 501


class TestLLMFactoryForAllPhases:
    @pytest.mark.asyncio
    async def test_factory_chain(self):
        from agentportcore.engine.infrastructure.llm_gateway.factory_adapter import get_llm_factory
        factory = get_llm_factory()
        assert factory is not None
        llm = factory.create_llm()
        assert llm is not None
        assert hasattr(llm, "ainvoke")


class TestLLMReferencesInAllServices:
    def test_all_phase_services_reference_llm_factory(self):
        services = [
            ("planner_agent", "agentportcore/engine/domain/dynamic/services/planner_agent.py"),
            ("dynamic_execution_mode", "agentportcore/engine/domain/dynamic/services/dynamic_execution_mode.py"),
        ]
        for label, relpath in services:
            with open(_SRC_ROOT / relpath) as f:
                content = f.read()
            assert "get_llm_factory" in content, label


if __name__ == "__main__":
    pytest.main([__file__, "-v"])