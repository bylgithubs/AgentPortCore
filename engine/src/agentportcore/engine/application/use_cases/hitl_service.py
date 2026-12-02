from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.value_objects.approval import ApprovalStatus
from loguru import logger


@dataclass
class ApprovalRequest:
    request_id: str
    run_id: str
    step_id: str
    tool_name: str
    tool_args: dict
    risk_level: str
    reason: str
    requester_uid: str
    status: ApprovalStatus = ApprovalStatus.PENDING
    approver_uid: str | None = None
    approver_comment: str | None = None
    created_at: float = field(default_factory=time.time)
    resolved_at: float | None = None
    timeout_at: float = 0

    def __post_init__(self) -> None:
        if not self.timeout_at:
            self.timeout_at = self.created_at + get_settings().approval_timeout_seconds

    def is_expired(self) -> bool:
        return self.status == ApprovalStatus.PENDING and time.time() > self.timeout_at


class HITLApprovalService:
    """Human-in-the-Loop 审批闭环服务

    生命周期:
      governance.assess_tool() → requires_approval=True
        → create_request() 创建审批请求 (status=pending)
        → Run 暂停 (await wait_for_approval)
        → 人工审批 (approve/reject) 或 超时
        → Run 恢复 或 终止
    """

    _instance: HITLApprovalService | None = None

    def __new__(cls) -> HITLApprovalService:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._requests: dict[str, ApprovalRequest] = {}
        self._run_pending_map: dict[str, list[str]] = {}
        self._events: dict[str, asyncio.Event] = {}

    def create_request(
        self,
        *,
        run_id: str,
        step_id: str,
        tool_name: str,
        tool_args: dict,
        risk_level: str,
        reason: str,
        requester_uid: str = "system",
        timeout_seconds: int | None = None,
    ) -> ApprovalRequest:
        request_id = f"apr_{uuid.uuid4().hex[:12]}"
        req = ApprovalRequest(
            request_id=request_id,
            run_id=run_id,
            step_id=step_id,
            tool_name=tool_name,
            tool_args=tool_args,
            risk_level=risk_level,
            reason=reason,
            requester_uid=requester_uid,
        )
        if timeout_seconds is not None:
            req.timeout_at = req.created_at + timeout_seconds
        self._requests[request_id] = req
        self._run_pending_map.setdefault(run_id, []).append(request_id)
        self._events[request_id] = asyncio.Event()
        logger.info(f"HITL approval created: {request_id} run={run_id} tool={tool_name} risk={risk_level}")
        return req

    async def wait_for_approval(self, request_id: str) -> ApprovalRequest:
        req = self._requests.get(request_id)
        if req is None:
            raise KeyError(f"Approval request {request_id} not found")
        if req.status != ApprovalStatus.PENDING:
            return req

        get_settings()
        timeout = max(1.0, req.timeout_at - time.time())
        event = self._events.get(request_id)
        if event is None:
            event = asyncio.Event()
            self._events[request_id] = event

        try:
            await asyncio.wait_for(event.wait(), timeout=timeout)
        except TimeoutError:
            if req.status == ApprovalStatus.PENDING:
                req.status = ApprovalStatus.TIMEOUT
                req.resolved_at = time.time()
                logger.warning(f"HITL approval timed out: {request_id}")

        return req

    def approve(self, request_id: str, *, approver_uid: str = "admin", comment: str | None = None) -> ApprovalRequest:
        req = self._requests.get(request_id)
        if req is None:
            raise KeyError(f"Approval request {request_id} not found")
        if req.status != ApprovalStatus.PENDING:
            logger.warning(f"Cannot approve request {request_id}: status={req.status}")
            return req
        req.status = ApprovalStatus.APPROVED
        req.approver_uid = approver_uid
        req.approver_comment = comment
        req.resolved_at = time.time()
        if req.run_id in self._run_pending_map:
            self._run_pending_map[req.run_id] = [r for r in self._run_pending_map[req.run_id] if r != request_id]
        event = self._events.pop(request_id, None)
        if event:
            event.set()
        logger.info(f"HITL approval approved: {request_id} by {approver_uid}")
        return req

    def reject(self, request_id: str, *, approver_uid: str = "admin", comment: str | None = None) -> ApprovalRequest:
        req = self._requests.get(request_id)
        if req is None:
            raise KeyError(f"Approval request {request_id} not found")
        if req.status != ApprovalStatus.PENDING:
            logger.warning(f"Cannot reject request {request_id}: status={req.status}")
            return req
        req.status = ApprovalStatus.REJECTED
        req.approver_uid = approver_uid
        req.approver_comment = comment or "Rejected by approver"
        req.resolved_at = time.time()
        if req.run_id in self._run_pending_map:
            self._run_pending_map[req.run_id] = [r for r in self._run_pending_map[req.run_id] if r != request_id]
        event = self._events.pop(request_id, None)
        if event:
            event.set()
        logger.info(f"HITL approval rejected: {request_id} by {approver_uid}")
        return req

    def cancel_for_run(self, run_id: str, *, reason: str = "run_cancelled") -> int:
        request_ids = list(self._run_pending_map.get(run_id, []))
        count = 0
        for rid in request_ids:
            req = self._requests.get(rid)
            if req and req.status == ApprovalStatus.PENDING:
                req.status = ApprovalStatus.CANCELLED
                req.reason = f"{req.reason}; {reason}"
                req.resolved_at = time.time()
                event = self._events.pop(rid, None)
                if event:
                    event.set()
                count += 1
        self._run_pending_map.pop(run_id, None)
        return count

    def get_request(self, request_id: str) -> ApprovalRequest | None:
        return self._requests.get(request_id)

    def list_requests(
        self,
        *,
        status: ApprovalStatus | None = None,
        run_id: str | None = None,
        limit: int = 50,
    ) -> list[ApprovalRequest]:
        reqs = list(self._requests.values())
        if status:
            reqs = [r for r in reqs if r.status == status]
        if run_id:
            reqs = [r for r in reqs if r.run_id == run_id]
        reqs.sort(key=lambda r: r.created_at, reverse=True)
        return reqs[:limit]

    def list_pending_for_run(self, run_id: str) -> list[ApprovalRequest]:
        ids = self._run_pending_map.get(run_id, [])
        return [self._requests[rid] for rid in ids if rid in self._requests]

    def run_has_pending(self, run_id: str) -> bool:
        return bool(self._run_pending_map.get(run_id))

    def snapshot(self) -> dict[str, Any]:
        by_status: dict[str, int] = {}
        for r in self._requests.values():
            by_status[r.status.value] = by_status.get(r.status.value, 0) + 1
        return {
            "total": len(self._requests),
            "by_status": by_status,
            "pending_runs": len(self._run_pending_map),
        }

    def create_multi_level_request(
        self,
        *,
        run_id: str,
        step_id: str,
        tool_name: str,
        tool_args: dict,
        risk_level: str,
        reason: str,
        requester_uid: str = "system",
        approver_chain: list[str] | None = None,
        timeout_seconds: int | None = None,
    ) -> list[ApprovalRequest]:
        """CRITICAL 多级审批 — 创建串行审批链.

        approver_chain 默认为 ["l1_manager", "l2_director"], 每级通过后才进入下一级.
        返回按顺序排列的 ApprovalRequest 列表 (仅首个为 PENDING, 其余为 PENDING_WAITING).
        """
        chain = approver_chain or ["l1_manager", "l2_director"]
        requests: list[ApprovalRequest] = []
        for idx, approver_role in enumerate(chain):
            req = self.create_request(
                run_id=run_id,
                step_id=f"{step_id}_level{idx + 1}",
                tool_name=tool_name,
                tool_args={**tool_args, "approver_role": approver_role, "level": idx + 1},
                risk_level=risk_level,
                reason=f"[multi-level {idx + 1}/{len(chain)}] {reason}",
                requester_uid=requester_uid,
                timeout_seconds=timeout_seconds,
            )
            requests.append(req)
        logger.info(
            f"HITL multi-level approval created for run={run_id}: "
            f"{len(requests)} levels, chain={chain}"
        )
        return requests

    async def wait_for_multi_level_approval(
        self,
        requests: list[ApprovalRequest],
    ) -> ApprovalRequest:
        """串行等待多级审批链全部通过, 任一级拒绝/超时即返回该级结果."""
        last_result: ApprovalRequest | None = None
        for req in requests:
            resolved = await self.wait_for_approval(req.request_id)
            last_result = resolved
            status_value = resolved.status.value if hasattr(resolved.status, "value") else str(resolved.status)
            if status_value not in ("approved",):
                logger.warning(
                    f"HITL multi-level approval stopped at level {resolved.step_id}: "
                    f"status={status_value}"
                )
                return resolved
        logger.info(f"HITL multi-level approval all levels passed for run={requests[0].run_id}")
        return last_result or requests[-1]


hitl_service = HITLApprovalService()
