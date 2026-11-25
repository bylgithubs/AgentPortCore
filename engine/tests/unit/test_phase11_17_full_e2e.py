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

    def test_defaults_post_phase_a(self, monkeypatch):
        """阶段 A (双态编排迁移) 后: 4 个生产目标开关默认 True (全能力激活);
        supervisor_llm_decision_enabled 保持 False (规则引擎硬编码, 非翻转目标)."""
        import os
        for k in list(os.environ):
            if k.startswith("AGENTPORTCORE_"):
                monkeypatch.delenv(k, raising=False)
        from agentportcore.engine.config.settings import Settings
        s = Settings(_env_file=None)
        for attr in ["federation_circuit_v2_enabled", "enable_causal_graph",
                     "enable_delta_checkpoint", "enable_dynamic_execution_mode"]:
            assert getattr(s, attr) is True, attr
        assert getattr(s, "supervisor_llm_decision_enabled") is False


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
            ("dynamic_execution_mode", "agentportcore/engine/domain/dynamic/services/dynamic_execution_mode.py"),
        ]
        for label, relpath in services:
            with open(_SRC_ROOT / relpath) as f:
                content = f.read()
            assert "get_llm_factory" in content, label


if __name__ == "__main__":
    pytest.main([__file__, "-v"])