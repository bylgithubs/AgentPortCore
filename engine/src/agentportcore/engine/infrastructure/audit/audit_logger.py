from __future__ import annotations

import asyncio
import hashlib
import json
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
    chain_hash: str = ""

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
            "chain_hash": self.chain_hash,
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
        self._pg_pool: Any = None
        self._last_hash: str = "genesis"

    def set_pg_pool(self, pg_pool: Any) -> None:
        self._pg_pool = pg_pool

    async def _ensure_pg_pool(self) -> Any | None:
        if self._pg_pool is not None:
            return self._pg_pool
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            pool = getattr(db_manager, "pg_pool", None)
            if pool is not None:
                self._pg_pool = pool
                return pool
        except Exception:
            pass
        try:
            import os

            import asyncpg
            db_url = (
                os.environ.get("AGENTPORTCORE_DATABASE_URL")
                or os.environ.get("DATABASE_URL", "")
                or os.environ.get("AGENTPORTCORE_DB_URL", "")
            )
            if not db_url:
                return None
            db_url = db_url.replace("postgresql+asyncpg://", "postgresql://").replace(
                "postgresql+psycopg://", "postgresql://"
            )
            self._pg_pool = await asyncpg.create_pool(
                db_url, min_size=1, max_size=4, command_timeout=10.0,
            )
            return self._pg_pool
        except Exception:
            return None

    def _compute_chain_hash(self, entry: AuditEntry) -> str:
        payload = json.dumps({
            "entry_id": entry.entry_id,
            "actor_id": entry.actor_id,
            "action": entry.action,
            "resource_type": entry.resource_type,
            "resource_id": entry.resource_id,
            "timestamp": entry.timestamp,
            "prev_hash": self._last_hash,
        }, sort_keys=True)
        h = hashlib.sha256(payload.encode()).hexdigest()
        self._last_hash = h
        return h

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
        persist: bool = True,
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
        entry.chain_hash = self._compute_chain_hash(entry)

        self._entries.append(entry)
        if len(self._entries) > self._max_entries:
            self._entries = self._entries[-self._max_entries :]

        if persist:
            self._persist_to_pg(entry)

        log_level = "WARNING" if is_security_event else "DEBUG"
        getattr(logger, log_level.lower())(
            f"audit: actor={actor_id} action={action} "
            f"resource={resource_type}:{resource_id} security={is_security_event} "
            f"hash={entry.chain_hash[:12]}"
        )
        return entry

    def _persist_to_pg(self, entry: AuditEntry) -> None:
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                asyncio.ensure_future(self._persist_async(entry))
            else:
                asyncio.run(self._persist_async(entry))
        except RuntimeError:
            pass
        except Exception as exc:
            logger.debug(f"[AuditLogger] persist failed: {exc}")

    async def _persist_async(self, entry: AuditEntry) -> None:
        if self._pg_pool is None:
            await self._ensure_pg_pool()
        if self._pg_pool is None:
            return
        meta = dict(entry.metadata) if entry.metadata else {}
        if entry.before_json is not None:
            meta.setdefault("before", entry.before_json)
        if entry.after_json is not None:
            meta.setdefault("after", entry.after_json)
        meta.setdefault("entry_id", entry.entry_id)
        meta.setdefault("chain_hash", entry.chain_hash)
        meta.setdefault("is_security_event", entry.is_security_event)
        try:
            payload = json.dumps(meta, default=str) if meta else None
        except (TypeError, ValueError):
            payload = None
        try:
            async with self._pg_pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO audit_logs (
                        event_type, tenant_id, uid, resource_type, resource_id,
                        action, result, layer, metadata_json, ip
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb, $10)
                    """,
                    entry.action,
                    meta.get("tenant_id") or "global",
                    entry.actor_id,
                    entry.resource_type,
                    entry.resource_id,
                    meta.get("action"),
                    meta.get("result"),
                    meta.get("layer"),
                    payload,
                    entry.client_ip or meta.get("ip"),
                )
        except Exception as exc:
            logger.debug(f"[AuditLogger] pg persist error: {exc}")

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

    async def verify_chain(self, limit: int = 100) -> dict[str, Any]:
        if self._pg_pool is None:
            await self._ensure_pg_pool()
        if self._pg_pool is None:
            return {"verified": False, "reason": "no pg pool"}
        try:
            async with self._pg_pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT metadata_json->>'entry_id' AS entry_id,
                           EXTRACT(EPOCH FROM created_at) AS timestamp,
                           metadata_json->>'chain_hash' AS chain_hash
                    FROM audit_logs
                    WHERE metadata_json ? 'chain_hash'
                    ORDER BY created_at ASC
                    LIMIT $1
                    """,
                    limit,
                )
            entries = list(rows)
            prev_hash = "genesis"
            broken = 0
            for row in entries:
                payload = json.dumps({
                    "entry_id": row["entry_id"],
                    "timestamp": float(row["timestamp"]),
                    "prev_hash": prev_hash,
                }, sort_keys=True)
                expected = hashlib.sha256(payload.encode()).hexdigest()
                if row["chain_hash"] != expected:
                    broken += 1
                prev_hash = row["chain_hash"]
            return {
                "verified": broken == 0,
                "checked": len(entries),
                "broken_links": broken,
            }
        except Exception as exc:
            return {"verified": False, "reason": str(exc)}


audit_logger = AuditLogger()