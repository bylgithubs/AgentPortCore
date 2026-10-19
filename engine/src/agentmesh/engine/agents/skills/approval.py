from __future__ import annotations

from dataclasses import dataclass

from loguru import logger


@dataclass
class ToolApprovalRequest:
    request_id: str
    run_id: str
    tool_name: str
    tool_args: dict
    args_hash: str
    skill_id: str | None = None
    status: str = "pending"
    approver_id: str | None = None
    approved_at: str | None = None
    reason: str | None = None
    created_at: float = 0.0


class ToolApprovalService:
    async def request_approval(
        self,
        run_id: str,
        tool_name: str,
        tool_args: dict,
        skill_id: str | None = None,
    ) -> ToolApprovalRequest:
        import hashlib
        import json
        import time
        import uuid

        args_str = json.dumps(tool_args, sort_keys=True, default=str)
        args_hash = hashlib.sha256(args_str.encode()).hexdigest()[:16]
        req = ToolApprovalRequest(
            request_id=uuid.uuid4().hex,
            run_id=run_id,
            tool_name=tool_name,
            tool_args=tool_args,
            args_hash=args_hash,
            skill_id=skill_id,
            created_at=time.time(),
        )
        self._pending[req.request_id] = req
        logger.warning(f"tool approval requested: run={run_id} tool={tool_name} req={req.request_id}")
        return req

    def approve(self, request_id: str, approver_id: str | None = None) -> ToolApprovalRequest | None:
        req = self._pending.get(request_id)
        if req:
            import time

            req.status = "approved"
            req.approver_id = approver_id
            req.approved_at = str(time.time())
            logger.info(f"tool approval approved: req={request_id}")
        return req

    def reject(
        self, request_id: str, approver_id: str | None = None, reason: str | None = None
    ) -> ToolApprovalRequest | None:
        req = self._pending.get(request_id)
        if req:
            import time

            req.status = "rejected"
            req.approver_id = approver_id
            req.approved_at = str(time.time())
            req.reason = reason
            logger.warning(f"tool approval rejected: req={request_id} reason={reason}")
        return req

    def get(self, request_id: str) -> ToolApprovalRequest | None:
        return self._pending.get(request_id)

    def list_pending(self) -> list[ToolApprovalRequest]:
        return [r for r in self._pending.values() if r.status == "pending"]


tool_approval_service = ToolApprovalService()
