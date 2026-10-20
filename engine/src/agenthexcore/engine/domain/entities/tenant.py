from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass
class Quota:
    max_runs_per_day: int = 1000
    max_concurrent_runs: int = 50
    max_tokens_per_day: int = 10_000_000
    max_agents: int = 20
    max_storage_mb: int = 5000
    max_llm_calls_per_minute: int = 200
    federation_enabled: bool = False
    p2p_enabled: bool = False

    def with_overrides(self, overrides: dict[str, Any]) -> Quota:
        data = {**self.__dict__, **overrides}
        return Quota(**data)


@dataclass
class UsageBucket:
    runs_today: int = 0
    tokens_today: int = 0
    llm_calls_last_minute: int = 0
    concurrent_runs: int = 0
    storage_mb: int = 0
    last_reset_at: datetime = field(default_factory=lambda: datetime.now(UTC).replace(tzinfo=None))
    last_minute_bucket: int = 0

    def increment_run(self, tokens: int = 0) -> None:
        self.runs_today += 1
        self.tokens_today += tokens
        self.concurrent_runs += 1

    def decrement_run(self, tokens: int = 0) -> None:
        self.concurrent_runs = max(0, self.concurrent_runs - 1)

    def increment_llm_call(self) -> None:
        self.llm_calls_last_minute += 1

    def reset_daily_if_needed(self, now: datetime | None = None) -> None:
        now = now or datetime.now(UTC).replace(tzinfo=None)
        if (now - self.last_reset_at).days >= 1:
            self.runs_today = 0
            self.tokens_today = 0
            self.llm_calls_last_minute = 0
            self.last_reset_at = now
            self.last_minute_bucket = 0

    def reset_minute_if_needed(self, now: datetime | None = None) -> None:
        now = now or datetime.now(UTC).replace(tzinfo=None)
        current_bucket = int(now.timestamp() // 60)
        if current_bucket != self.last_minute_bucket:
            self.llm_calls_last_minute = 0
            self.last_minute_bucket = current_bucket


@dataclass
class Tenant:
    tenant_id: str
    name: str
    plan: str = "free"
    api_key_hash: str = ""
    quota: Quota = field(default_factory=Quota)
    usage: UsageBucket = field(default_factory=UsageBucket)
    is_active: bool = True
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC).replace(tzinfo=None))

    def check_run_allowed(self) -> tuple[bool, str | None]:
        if not self.is_active:
            return False, "tenant inactive"
        self.usage.reset_daily_if_needed()
        self.usage.reset_minute_if_needed()
        if self.usage.runs_today >= self.quota.max_runs_per_day:
            return False, f"daily run quota exceeded ({self.quota.max_runs_per_day})"
        if self.usage.concurrent_runs >= self.quota.max_concurrent_runs:
            return False, f"concurrent run quota exceeded ({self.quota.max_concurrent_runs})"
        return True, None

    def check_llm_call_allowed(self) -> tuple[bool, str | None]:
        self.usage.reset_minute_if_needed()
        if self.usage.llm_calls_last_minute >= self.quota.max_llm_calls_per_minute:
            return False, f"LLM RPM quota exceeded ({self.quota.max_llm_calls_per_minute})"
        return True, None

    def check_token_budget(self, tokens: int) -> tuple[bool, str | None]:
        self.usage.reset_daily_if_needed()
        if self.usage.tokens_today + tokens > self.quota.max_tokens_per_day:
            return False, f"daily token budget exceeded ({self.quota.max_tokens_per_day})"
        return True, None
