from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class SecurityGatewayPort(Protocol):
    """安全闸门抽象。"""

    async def verify_four_layer_gate(self, uid: str, project_id: int | None, thread_id: str, run_id: str) -> bool: ...
