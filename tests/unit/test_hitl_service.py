from __future__ import annotations

import asyncio

import pytest
from agentportcore.engine.application.use_cases.hitl_service import (
    ApprovalStatus,
    HITLApprovalService,
    hitl_service,
)


@pytest.fixture(autouse=True)
def _reset_hitl():
    hitl_service._requests.clear()
    hitl_service._run_pending_map.clear()
    hitl_service._events.clear()
    yield


class TestHITLApprovalService:
    def test_create_request(self):
        req = hitl_service.create_request(
            run_id="run_001",
            step_id="step_001",
            tool_name="execute_shell",
            tool_args={"command": "ls"},
            risk_level="L2_APPROVAL",
            reason="dangerous keyword",
        )
        assert req.request_id.startswith("apr_")
        assert req.status == ApprovalStatus.PENDING
        assert req.run_id == "run_001"
        assert req.is_expired() is False

    def test_create_request_auto_timeout(self):
        req = hitl_service.create_request(
            run_id="run_t",
            step_id="step_t",
            tool_name="payment",
            tool_args={"amount": 500},
            risk_level="L2_APPROVAL",
            reason="payment",
        )
        assert req.timeout_at > req.created_at

    def test_create_request_custom_timeout(self):
        req = hitl_service.create_request(
            run_id="run_t2",
            step_id="step_t2",
            tool_name="payment",
            tool_args={},
            risk_level="L2_APPROVAL",
            reason="payment",
            timeout_seconds=60,
        )
        assert abs((req.timeout_at - req.created_at) - 60) < 1.0

    def test_approve(self):
        req = hitl_service.create_request(
            run_id="run_a",
            step_id="step_a",
            tool_name="delete_all",
            tool_args={},
            risk_level="L2_APPROVAL",
            reason="dangerous",
        )
        result = hitl_service.approve(req.request_id, approver_uid="u_admin", comment="OK")
        assert result.status == ApprovalStatus.APPROVED
        assert result.approver_uid == "u_admin"
        assert result.approver_comment == "OK"
        assert result.resolved_at is not None

    def test_reject(self):
        req = hitl_service.create_request(
            run_id="run_r",
            step_id="step_r",
            tool_name="shell",
            tool_args={},
            risk_level="L3_REVIEW",
            reason="very dangerous",
        )
        result = hitl_service.reject(req.request_id, comment="Not allowed")
        assert result.status == ApprovalStatus.REJECTED
        assert result.approver_comment == "Not allowed"

    def test_double_approve_is_noop(self):
        req = hitl_service.create_request(
            run_id="run_da",
            step_id="step_da",
            tool_name="write_file",
            tool_args={},
            risk_level="L2_APPROVAL",
            reason="write",
        )
        hitl_service.approve(req.request_id)
        result = hitl_service.approve(req.request_id)
        assert result.status == ApprovalStatus.APPROVED

    @pytest.mark.asyncio
    async def test_wait_for_approval_resolves(self):
        req = hitl_service.create_request(
            run_id="run_w",
            step_id="step_w",
            tool_name="payment",
            tool_args={"amount": 100},
            risk_level="L2_APPROVAL",
            reason="payment",
        )

        async def _resolve():
            await asyncio.sleep(0.1)
            hitl_service.approve(req.request_id)

        wait_task = asyncio.create_task(hitl_service.wait_for_approval(req.request_id))
        resolve_task = asyncio.create_task(_resolve())
        await resolve_task
        waited = await wait_task
        assert waited.status == ApprovalStatus.APPROVED

    @pytest.mark.asyncio
    async def test_wait_for_approval_timeout(self):
        req = hitl_service.create_request(
            run_id="run_wt",
            step_id="step_wt",
            tool_name="payment",
            tool_args={},
            risk_level="L2_APPROVAL",
            reason="payment",
            timeout_seconds=1,
        )
        waited = await asyncio.wait_for(
            hitl_service.wait_for_approval(req.request_id),
            timeout=5,
        )
        assert waited.status == ApprovalStatus.TIMEOUT

    def test_cancel_for_run(self):
        hitl_service.create_request(
            run_id="run_c1",
            step_id="step_c1",
            tool_name="shell",
            tool_args={},
            risk_level="L2_APPROVAL",
            reason="dangerous",
        )
        hitl_service.create_request(
            run_id="run_c1",
            step_id="step_c2",
            tool_name="delete",
            tool_args={},
            risk_level="L2_APPROVAL",
            reason="dangerous",
        )
        count = hitl_service.cancel_for_run("run_c1", reason="test cancel")
        assert count == 2
        assert not hitl_service.run_has_pending("run_c1")

    def test_list_requests_filter(self):
        hitl_service.create_request(
            run_id="run_l1",
            step_id="step_l1",
            tool_name="payment",
            tool_args={},
            risk_level="L2_APPROVAL",
            reason="payment",
        )
        hitl_service.create_request(
            run_id="run_l2",
            step_id="step_l2",
            tool_name="shell",
            tool_args={},
            risk_level="L3_REVIEW",
            reason="shell",
        )
        reqs = hitl_service.list_requests(run_id="run_l1")
        assert len(reqs) == 1
        assert reqs[0].run_id == "run_l1"

        approved = hitl_service.list_requests(status=ApprovalStatus.APPROVED)
        assert len(approved) == 0
        all_reqs = hitl_service.list_requests()
        assert len(all_reqs) == 2

    def test_run_has_pending(self):
        assert not hitl_service.run_has_pending("empty_run")
        hitl_service.create_request(
            run_id="run_p",
            step_id="step_p",
            tool_name="shell",
            tool_args={},
            risk_level="L2_APPROVAL",
            reason="dangerous",
        )
        assert hitl_service.run_has_pending("run_p")
        hitl_service.approve(hitl_service.list_pending_for_run("run_p")[0].request_id)
        assert not hitl_service.run_has_pending("run_p")

    def test_snapshot(self):
        hitl_service.create_request(
            run_id="run_s",
            step_id="step_s",
            tool_name="shell",
            tool_args={},
            risk_level="L2_APPROVAL",
            reason="dangerous",
        )
        snap = hitl_service.snapshot()
        assert snap["total"] == 1
        assert snap["by_status"].get("pending", 0) == 1
        assert snap["pending_runs"] == 1

    def test_singleton(self):
        s1 = HITLApprovalService()
        s2 = HITLApprovalService()
        assert s1 is s2
