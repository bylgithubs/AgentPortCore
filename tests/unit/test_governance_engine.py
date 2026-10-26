from __future__ import annotations

import pytest
from agentportcore.engine.domain.stable import PARAM_THRESHOLD_RULES, RiskLevel
from agentportcore.engine.domain.stable.services.governance import GovernanceEngine, governance


@pytest.fixture(autouse=True)
def _reset_governance():
    governance._tool_overrides.clear()
    governance._param_rules = list(PARAM_THRESHOLD_RULES)
    yield


class TestGovernanceEngine:
    def test_safe_read_tool_is_l0(self):
        result = governance.assess_tool("kb_search", {"query": "hello"})
        assert result.risk_level == RiskLevel.L0_AUTO
        assert not result.requires_approval

    def test_dangerous_tool_is_l2(self):
        result = governance.assess_tool("execute_shell", {"command": "ls"})
        assert result.risk_level >= RiskLevel.L1_THRESHOLD

    def test_payment_tool_is_l2(self):
        result = governance.assess_tool("process_payment", {"amount": 50000})
        assert result.requires_approval
        assert result.risk_level >= RiskLevel.L2_APPROVAL

    def test_threshold_triggers_l2(self):
        result = governance.assess_tool("refund", {"refund_amount": 5000})
        assert result.risk_level == RiskLevel.L2_APPROVAL

    def test_small_amount_stays_low(self):
        governance.register_tool_risk("batch_export", RiskLevel.L0_AUTO)
        governance._param_rules.append(
            {"param": "amount", "operator": "gt", "value": 10000, "risk_boost": RiskLevel.L2_APPROVAL}
        )
        result = governance.assess_tool("batch_export", {"amount": 50})
        assert result.risk_level < RiskLevel.L2_APPROVAL

    def test_path_matching_triggers_risk(self):
        result = governance.assess_tool("write_file", {"path": "/etc/passwd"})
        assert result.risk_level >= RiskLevel.L2_APPROVAL

    def test_delete_count_threshold(self):
        result = governance.assess_tool("bulk_delete", {"delete_count": 500})
        assert result.risk_level >= RiskLevel.L1_THRESHOLD

    def test_empty_args_returns_default(self):
        result = governance.assess_tool("kb_search")
        assert result.risk_level == RiskLevel.L0_AUTO
        assert result.tool_name == "kb_search"

    def test_tool_override(self):
        governance.register_tool_risk("kb_search", RiskLevel.L2_APPROVAL)
        result = governance.assess_tool("kb_search", {"query": "test"})
        assert result.risk_level == RiskLevel.L2_APPROVAL

    def test_complexity_assessment(self):
        result_l1 = governance.assess_agent_complexity("L1", "test")
        result_l4 = governance.assess_agent_complexity("L4", "test")
        assert result_l1 == RiskLevel.L0_AUTO
        assert result_l4 == RiskLevel.L2_APPROVAL


class TestGovernanceSingleton:
    def test_singleton(self):
        g1 = GovernanceEngine()
        g2 = GovernanceEngine()
        assert g1 is g2
