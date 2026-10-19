from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime


@dataclass
class PromptTemplate:
    id: str
    name: str
    agent_slug: str
    version: str
    template: str
    variables: list[str] = field(default_factory=list)
    strategy: str = "system"
    is_active: bool = True
    ab_variant: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC).replace(tzinfo=None))
