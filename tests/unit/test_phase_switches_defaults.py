"""Phase 11-17 Settings 开关默认值锁定测试.

实施方案明确要求: 所有 Phase 11-17 开关默认 False, 保持 Phase 1-10 原有行为不变.
此测试防止未来误改默认值破坏向后兼容.
"""
from __future__ import annotations

import os

import pytest


PHASE11_17_SWITCHES: list[tuple[str, bool]] = [
    ("enable_supervisor_loop", False),
    ("supervisor_llm_decision_enabled", False),
    ("enable_batch_replanner", False),
    ("enable_tiered_blackboard", False),
    ("federation_circuit_v2_enabled", False),
    ("enable_dynamic_execution_mode", False),
    ("enable_dynamic_mode_llm", False),
    ("enable_causal_graph", False),
    ("enable_delta_checkpoint", False),
]


class TestPhase11_17SwitchDefaults:
    """强制锁定 Phase 11-17 开关默认值为 False."""

    @pytest.fixture(autouse=True)
    def _clear_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for name, _ in PHASE11_17_SWITCHES:
            monkeypatch.delenv(name.upper(), raising=False)
            monkeypatch.delenv(f"AGENTPORTCORE_{name.upper()}", raising=False)

    def test_all_default_false(self):
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        for field_name, expected in PHASE11_17_SWITCHES:
            actual = getattr(s, field_name)
            assert actual == expected, (
                f"Settings.{field_name} 默认值应为 {expected}, 实际为 {actual}. "
                f"Phase 11-17 开关必须默认 False 以保持 Phase 1-10 向后兼容."
            )