from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from agentportcore.engine.planning.constraint_modeling import (
    ConstraintCheckResult,
    ConstraintModeler,
    ConstraintValidationResult,
)


@pytest.fixture
def modeler() -> ConstraintModeler:
    return ConstraintModeler()


class TestConstraintValidationResult:
    def test_satisfaction_rate_all_satisfied(self):
        results = [
            ConstraintCheckResult("time", True),
            ConstraintCheckResult("cost", True),
        ]
        r = ConstraintValidationResult(all_satisfied=True, results=results)
        assert r.satisfaction_rate == 1.0

    def test_satisfaction_rate_partial(self):
        results = [
            ConstraintCheckResult("time", True),
            ConstraintCheckResult("cost", False),
        ]
        r = ConstraintValidationResult(all_satisfied=False, results=results)
        assert r.satisfaction_rate == 0.5

    def test_satisfaction_rate_empty(self):
        r = ConstraintValidationResult(all_satisfied=True, results=[])
        assert r.satisfaction_rate == 1.0


class TestMergeBranchResults:
    def test_all_required_all_success(self, modeler: ConstraintModeler):
        branches = {
            "b1": {"success": True, "result": "r1"},
            "b2": {"success": True, "result": "r2"},
        }
        result = modeler.merge_branch_results(branches, strategy="all_required")
        assert result["merged"] is True
        assert result["failed_branches"] == []

    def test_all_required_one_fails(self, modeler: ConstraintModeler):
        branches = {
            "b1": {"success": True, "result": "r1"},
            "b2": {"success": False, "error": "fail"},
        }
        result = modeler.merge_branch_results(branches, strategy="all_required")
        assert result["merged"] is False
        assert "b2" in result["failed_branches"]

    def test_majority_passes(self, modeler: ConstraintModeler):
        branches = {
            "b1": {"success": True, "result": "r1"},
            "b2": {"success": True, "result": "r2"},
            "b3": {"success": False, "error": "fail"},
        }
        result = modeler.merge_branch_results(branches, strategy="majority")
        assert result["merged"] is True

    def test_majority_fails(self, modeler: ConstraintModeler):
        branches = {
            "b1": {"success": True, "result": "r1"},
            "b2": {"success": False, "error": "fail"},
            "b3": {"success": False, "error": "fail"},
        }
        result = modeler.merge_branch_results(branches, strategy="majority")
        assert result["merged"] is False

    def test_first_success(self, modeler: ConstraintModeler):
        branches = {
            "b1": {"success": False, "error": "fail"},
            "b2": {"success": True, "result": "r2"},
            "b3": {"success": True, "result": "r3"},
        }
        result = modeler.merge_branch_results(branches, strategy="first_success")
        assert result["merged"] is True
        assert result["result"] == "r2"

    def test_first_success_none(self, modeler: ConstraintModeler):
        branches = {
            "b1": {"success": False, "error": "fail"},
        }
        result = modeler.merge_branch_results(branches, strategy="first_success")
        assert result["merged"] is False

    def test_priority_order(self, modeler: ConstraintModeler):
        branches = {
            "b1": {"success": True, "result": "r1"},
            "b2": {"success": True, "result": "r2"},
        }
        result = modeler.merge_branch_results(
            branches, strategy="priority", priority_order=["b2", "b1"]
        )
        assert result["merged"] is True
        assert result["result"] == "r2"

    def test_empty_branches(self, modeler: ConstraintModeler):
        result = modeler.merge_branch_results({}, strategy="all_required")
        assert result["merged"] is False

    def test_invalid_strategy_fallback(self, modeler: ConstraintModeler):
        branches = {"b1": {"success": True, "result": "r1"}}
        result = modeler.merge_branch_results(branches, strategy="invalid")
        assert result["strategy"] == "all_required"


class TestConcatResults:
    def test_strings_concatenated(self):
        result = ConstraintModeler._concat_results(["hello", "world"])
        assert "hello" in result and "world" in result

    def test_dicts_merged(self):
        result = ConstraintModeler._concat_results([{"a": 1}, {"b": 2}])
        assert result == {"a": 1, "b": 2}

    def test_lists_extended(self):
        result = ConstraintModeler._concat_results([[1, 2], [3, 4]])
        assert result == [1, 2, 3, 4]

    def test_empty_returns_none(self):
        assert ConstraintModeler._concat_results([]) is None

    def test_all_none_returns_none(self):
        assert ConstraintModeler._concat_results([None, None]) is None


class TestValidate:
    @pytest.mark.asyncio
    async def test_all_satisfied_no_constraints(self, modeler: ConstraintModeler):
        result = await modeler.validate({"tasks": []}, {})
        assert result.all_satisfied is True
        assert len(result.results) == 5

    @pytest.mark.asyncio
    async def test_time_deadline_violation(self):
        modeler = ConstraintModeler(config={"constraint_conflict_strategy": "none"})
        plan = {"tasks": [{"timeout_seconds": 100}]}
        result = await modeler.validate(plan, {"deadline": 10})
        time_result = next(r for r in result.results if r.constraint_type == "time")
        assert time_result.satisfied is False

    @pytest.mark.asyncio
    async def test_resource_violation(self):
        modeler = ConstraintModeler(config={"constraint_conflict_strategy": "none"})
        plan = {"required_resources": {"cpu": 8}}
        result = await modeler.validate(plan, {"available_resources": {"cpu": 4}})
        resource_result = next(r for r in result.results if r.constraint_type == "resource")
        assert resource_result.satisfied is False

    @pytest.mark.asyncio
    async def test_resource_satisfied(self, modeler: ConstraintModeler):
        plan = {"required_resources": {"cpu": 2}}
        result = await modeler.validate(plan, {"available_resources": {"cpu": 4}})
        resource_result = next(r for r in result.results if r.constraint_type == "resource")
        assert resource_result.satisfied is True

    @pytest.mark.asyncio
    async def test_permission_denied(self, modeler: ConstraintModeler):
        rbac = MagicMock()
        rbac.check_permission = AsyncMock(return_value=False)
        plan = {"tasks": [{"resource": "db", "action": "read"}]}
        result = await modeler.validate(plan, {"rbac_service": rbac, "uid": "user1"})
        perm_result = next(r for r in result.results if r.constraint_type == "permission")
        assert perm_result.satisfied is False

    @pytest.mark.asyncio
    async def test_permission_allowed(self, modeler: ConstraintModeler):
        rbac = MagicMock()
        rbac.check_permission = AsyncMock(return_value=True)
        plan = {"tasks": [{"resource": "db", "action": "read"}]}
        result = await modeler.validate(plan, {"rbac_service": rbac, "uid": "user1"})
        perm_result = next(r for r in result.results if r.constraint_type == "permission")
        assert perm_result.satisfied is True

    @pytest.mark.asyncio
    async def test_permission_skipped_without_rbac(self, modeler: ConstraintModeler):
        plan = {"tasks": [{"resource": "db"}]}
        result = await modeler.validate(plan, {"uid": "user1"})
        perm_result = next(r for r in result.results if r.constraint_type == "permission")
        assert perm_result.satisfied is True

    @pytest.mark.asyncio
    async def test_compliance_pii_masking_disabled(self, modeler: ConstraintModeler):
        plan = {"tasks": [{"description": "contains password info"}]}
        result = await modeler.validate(plan, {"pii_masking_enabled": False})
        comp_result = next(r for r in result.results if r.constraint_type == "compliance")
        assert comp_result.satisfied is False

    @pytest.mark.asyncio
    async def test_compliance_pii_masking_enabled(self, modeler: ConstraintModeler):
        plan = {"tasks": [{"description": "contains password info"}]}
        result = await modeler.validate(plan, {"pii_masking_enabled": True})
        comp_result = next(r for r in result.results if r.constraint_type == "compliance")
        assert comp_result.satisfied is True

    @pytest.mark.asyncio
    async def test_cost_over_budget(self):
        modeler = ConstraintModeler(config={"constraint_conflict_strategy": "none"})
        plan = {"estimated_cost_usd": 100.0}
        result = await modeler.validate(plan, {"budget_usd": 50.0})
        cost_result = next(r for r in result.results if r.constraint_type == "cost")
        assert cost_result.satisfied is False

    @pytest.mark.asyncio
    async def test_cost_within_budget(self, modeler: ConstraintModeler):
        plan = {"estimated_cost_usd": 30.0}
        result = await modeler.validate(plan, {"budget_usd": 50.0})
        cost_result = next(r for r in result.results if r.constraint_type == "cost")
        assert cost_result.satisfied is True

    @pytest.mark.asyncio
    async def test_degrade_cost_constraint(self, modeler: ConstraintModeler):
        plan = {"estimated_cost_usd": 100.0}
        result = await modeler.validate(plan, {"budget_usd": 50.0})
        assert "cost" in result.degraded_constraints
        assert result.all_satisfied is True

    @pytest.mark.asyncio
    async def test_compliance_not_degraded(self, modeler: ConstraintModeler):
        plan = {"tasks": [{"description": "password info"}]}
        result = await modeler.validate(plan, {"pii_masking_enabled": False})
        assert "compliance" not in result.degraded_constraints
        assert result.all_satisfied is False


class TestValidateBranchTopology:
    def test_no_tasks(self, modeler: ConstraintModeler):
        result = modeler.validate_branch_topology({"tasks": []})
        assert result.satisfied is True

    def test_undefined_dependency(self, modeler: ConstraintModeler):
        plan = {"tasks": [{"id": "t1", "depends_on": ["t99"]}]}
        result = modeler.validate_branch_topology(plan)
        assert result.satisfied is False

    def test_synthesis_missing_leaf_dep(self, modeler: ConstraintModeler):
        plan = {
            "tasks": [
                {"id": "t1"},
                {"id": "t2"},
                {"id": "synth", "depends_on": ["t1"]},
            ],
            "synthesis_task_id": "synth",
        }
        result = modeler.validate_branch_topology(plan)
        assert result.satisfied is False

    def test_valid_topology(self, modeler: ConstraintModeler):
        plan = {
            "tasks": [
                {"id": "t1"},
                {"id": "t2"},
                {"id": "synth", "depends_on": ["t1", "t2"]},
            ],
            "synthesis_task_id": "synth",
        }
        result = modeler.validate_branch_topology(plan)
        assert result.satisfied is True