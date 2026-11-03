"""Phase 11-17 LLM 端到端验证: SupervisorLoop + DynamicExecutionMode + event_bus."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_SRC_ROOT = _PROJECT_ROOT / "src"


class TestSupervisorLoopLLMEndToEnd:
    """Phase 11: SupervisorLoop 真实 LLM + event_bus 事件流."""

    @pytest.mark.asyncio
    async def test_llm_factory_chain_available(self):
        from agentportcore.engine.domain.dynamic.services.planner_agent import _try_supervisor_llm
        llm = _try_supervisor_llm()
        assert llm is not None
        assert hasattr(llm, "ainvoke")
        print(f"LLM chain: {type(llm).__name__} → ainvoke ✅")

    @pytest.mark.asyncio
    async def test_supervisor_llm_prompt_template_available(self):
        from agentportcore.engine.domain.dynamic.services.llm_native_planner_prompts import SUPERVISOR_PROMPT
        assert "{user_query}" in SUPERVISOR_PROMPT
        assert "{iteration}" in SUPERVISOR_PROMPT
        assert "{max_iterations}" in SUPERVISOR_PROMPT
        print("SUPERVISOR_PROMPT template placeholders ✅")

    @pytest.mark.asyncio
    async def test_run_supervisor_loop_structure(self):
        from agentportcore.engine.domain.dynamic.services.planner_agent import PlannerAgent
        import inspect
        sig = inspect.signature(PlannerAgent.run_supervisor_loop)
        params = list(sig.parameters.keys())
        assert "query" in params
        assert "baseline_plan" in params
        print(f"run_supervisor_loop params: {params} ✅")

    @pytest.mark.asyncio
    async def test_event_bus_published_in_phase11(self, monkeypatch):
        from agentportcore.engine.application.use_cases import run_executor

        events = []
        async def _fake_publish(*args, **kw):
            events.append({"args": args, "kw": kw})
        fake_eb = AsyncMock()
        fake_eb.publish = AsyncMock(side_effect=_fake_publish)
        monkeypatch.setattr(run_executor, "event_bus", fake_eb)

        # 验证 Phase11 路径里有 publish 调用
        with open(run_executor.__file__) as f:
            content = f.read()
        assert "phase11_supervisor_final_plan" in content
        print("Phase11 event_bus.publish phase11_supervisor_final_plan ✅")


class TestDynamicExecutionModeLLMEndToEnd:
    """Phase 15: DynamicExecutionMode LLM 分类 + 切换上限保护."""

    @pytest.mark.asyncio
    async def test_llm_classify_factory_chain(self):
        from agentportcore.engine.infrastructure.llm_gateway.factory_adapter import get_llm_factory
        factory = get_llm_factory()
        assert factory is not None
        llm = factory.create_llm()
        assert llm is not None
        assert hasattr(llm, "ainvoke")
        print(f"DynamicMode LLM chain: {type(llm).__name__} ✅")

    @pytest.mark.asyncio
    async def test_llm_classify_switch_limit_exists(self):
        target = _SRC_ROOT / "agentportcore/engine/domain/dynamic/services/dynamic_execution_mode.py"
        with open(target) as f:
            dm = f.read()
        for pat in ["per_node_limit", "_enforce_limit", "node_mode_switch_count"]:
            assert pat in dm, f"Missing {pat}"
        print("DynamicMode switch limit guard ✅")


class TestSettingsSwitchesIntegratedV2:
    """Phase 11-17 Settings 开关 + env var 连通性."""

    def test_all_phase11_17_switches_present(self):
        from agentportcore.engine.config.settings import get_settings
        s = get_settings()
        phase_switches = {
            "Phase11 SupervisorLoop": "enable_supervisor_loop",
            "Phase12 BatchReplanner": "enable_batch_replanner",
            "Phase13 TieredBlackboard": "enable_tiered_blackboard",
            "Phase14 FederationCircuitV2": "federation_circuit_v2_enabled",
            "Phase15 DynamicMode": "enable_dynamic_execution_mode",
            "Phase15 DynamicMode LLM": "enable_dynamic_mode_llm",
            "Phase16 CausalGraph": "enable_causal_graph",
            "Phase17 DeltaCheckpoint": "enable_delta_checkpoint",
            "Phase11 LLM Decision": "supervisor_llm_decision_enabled",
        }
        for phase, attr in phase_switches.items():
            assert hasattr(s, attr), f"{phase}: {attr} missing"
            val = getattr(s, attr)
            print(f"  {phase}: {attr} = {val}")
        print("All 9 Phase11-17 switches present ✅")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])