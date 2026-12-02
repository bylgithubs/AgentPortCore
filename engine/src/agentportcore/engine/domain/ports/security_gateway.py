from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass
class SecurityResult:
    passed: bool
    level: str | None = None
    details: Any = None


@runtime_checkable
class SecurityGatewayPort(Protocol):
    async def verify_project_access(
        self,
        uid: str,
        project_id: int | None,
    ) -> SecurityResult: ...

    async def verify_four_layer_gate(
        self,
        *,
        uid: str,
        project_id: int | None,
        thread_id: str | None,
        run_id: str | None = None,
    ) -> SecurityResult: ...

    async def verify_run_access(
        self,
        uid: str,
        run_id: str,
        *,
        expected_project_id: int | None = None,
    ) -> SecurityResult: ...

    async def verify_conversation_access(
        self,
        uid: str,
        thread_id: str,
        *,
        expected_project_id: int | None = None,
    ) -> SecurityResult: ...

    async def set_rls_user(self, uid: str) -> None: ...
