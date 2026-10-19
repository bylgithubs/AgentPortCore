from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass
class LeaseState:
    """Lease 状态纯逻辑。"""

    owner_worker_id: str | None = None
    lease_expires_at: datetime | None = None
    ttl_seconds: int = 60

    @property
    def is_expired(self) -> bool:
        if self.lease_expires_at is None:
            return True
        return datetime.now() > self.lease_expires_at

    @property
    def is_active(self) -> bool:
        return self.owner_worker_id is not None and not self.is_expired

    def can_acquire(self) -> bool:
        return self.owner_worker_id is None or self.is_expired

    def acquire(self, worker_id: str) -> None:
        from datetime import timedelta

        self.owner_worker_id = worker_id
        self.lease_expires_at = datetime.now() + timedelta(seconds=self.ttl_seconds)

    def renew(self) -> None:
        from datetime import timedelta

        if self.owner_worker_id is not None:
            self.lease_expires_at = datetime.now() + timedelta(seconds=self.ttl_seconds)

    def release(self) -> None:
        self.owner_worker_id = None
        self.lease_expires_at = None
