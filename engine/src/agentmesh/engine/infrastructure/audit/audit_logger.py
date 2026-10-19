from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from loguru import logger


@dataclass
class AuditEntry:
    entry_id: str
    actor_id: str
    action: str
    resource_type: str
    resource_id: str
    before_json: dict | None = None
    after_json: dict | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    timestamp: float = 0.0
    client_ip: str | None = None
    is_security_event: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "actor_id": self.actor_id,
            "action": self.action,
            "resource_type": self.resource_type,
            "resource_id": self.resource_id,
            "before": self.before_json,
            "after": self.after_json,
            "metadata": self.metadata,
            "timestamp": self.timestamp,
            "client_ip": self.client_ip,
            "is_security_event": self.is_security_event,
        }


class AuditLogger:
    _instance: AuditLogger | None = None

    def __new__(cls) -> AuditLogger:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._entries: list[AuditEntry] = []
        self._max_entries = 10000

    def log(
        self,
        action: str,
        resource_type: str,
        resource_id: str,
        actor_id: str = "system",
        before: dict | None = None,
        after: dict | None = None,
        metadata: dict[str, Any] | None = None,
        client_ip: str | None = None,
        is_security_event: bool = False,
    ) -> AuditEntry:
        entry = AuditEntry(
            entry_id=uuid.uuid4().hex,
            actor_id=actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            before_json=before,
            after_json=after,
            metadata=metadata or {},
            timestamp=time.time(),
            client_ip=client_ip,
            is_security_event=is_security_event,
        )
        self._entries.append(entry)
        if len(self._entries) > self._max_entries:
            self._entries = self._entries[-self._max_entries :]

        log_level = "WARNING" if is_security_event else "DEBUG"
        getattr(logger, log_level.lower())(
            f"audit: actor={actor_id} action={action} "
            f"resource={resource_type}:{resource_id} security={is_security_event}"
        )
        return entry

    def list(
        self,
        actor_id: str | None = None,
        action: str | None = None,
        resource_type: str | None = None,
        is_security_event: bool | None = None,
        limit: int = 100,
    ) -> list[AuditEntry]:
        results = self._entries
        if actor_id:
            results = [e for e in results if e.actor_id == actor_id]
        if action:
            results = [e for e in results if e.action == action]
        if resource_type:
            results = [e for e in results if e.resource_type == resource_type]
        if is_security_event is not None:
            results = [e for e in results if e.is_security_event == is_security_event]
        return results[-limit:]

    def security_events(self, limit: int = 50) -> list[AuditEntry]:
        return self.list(is_security_event=True, limit=limit)


audit_logger = AuditLogger()
