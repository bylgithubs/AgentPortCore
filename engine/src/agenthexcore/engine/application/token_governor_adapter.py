from __future__ import annotations

from agenthexcore.contracts.token_governor import TokenGovernorPort
from agenthexcore.engine.domain.services.token_governor import TokenGovernor as _TokenGovernor


class TokenGovernorAdapter(TokenGovernorPort):
    def __init__(self) -> None:
        self._inner = _TokenGovernor()

    async def check_and_consume(self, run_id: str, category: str, estimated_tokens: int) -> tuple[bool, int]:
        return await self._inner.check_and_consume(run_id, category, estimated_tokens)

    async def create_budget(
        self, run_id: str, total: int | None = None, category_ratios: dict[str, float] | None = None
    ) -> None:
        self._inner.create_budget(run_id, total=total, category_ratios=category_ratios)

    async def release(self, run_id: str) -> None:
        self._inner.release(run_id)
