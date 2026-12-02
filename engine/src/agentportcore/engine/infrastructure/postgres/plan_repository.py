from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime
from typing import Any

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row

logger = logging.getLogger(__name__)

_PLANS_UPSERT = """
INSERT INTO plans (plan_id, tenant_id, status, plan_type, complexity_level,
                   verify_step_id, waves, metadata)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (plan_id) DO UPDATE SET
    tenant_id = EXCLUDED.tenant_id,
    status = EXCLUDED.status,
    plan_type = EXCLUDED.plan_type,
    complexity_level = EXCLUDED.complexity_level,
    verify_step_id = EXCLUDED.verify_step_id,
    waves = EXCLUDED.waves,
    metadata = EXCLUDED.metadata,
    updated_at = NOW()
"""

_STEPS_UPSERT = """
INSERT INTO plan_steps (step_id, plan_id, tenant_id, agent, description,
                        action, status, depends_on, wave, result, metadata)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (step_id) DO UPDATE SET
    agent = EXCLUDED.agent,
    description = EXCLUDED.description,
    action = EXCLUDED.action,
    status = EXCLUDED.status,
    depends_on = EXCLUDED.depends_on,
    wave = EXCLUDED.wave,
    result = EXCLUDED.result,
    metadata = EXCLUDED.metadata,
    updated_at = NOW()
"""

_PLANS_DELETE = "DELETE FROM plans WHERE plan_id = %s"
_STEPS_DELETE = "DELETE FROM plan_steps WHERE plan_id = %s"


class PlanPostgresRepository:
    def __init__(self, dsn: str, tenant_id: str = "default") -> None:
        self._dsn = self._normalize_dsn(dsn)
        self._tenant_id = tenant_id
        self._lock = threading.Lock()
        self._conn: Connection | None = None

    @staticmethod
    def _normalize_dsn(dsn: str) -> str:
        if "://" in dsn:
            scheme, rest = dsn.split("://", 1)
            if "+" in scheme:
                scheme = scheme.split("+", 1)[0]
            dsn = f"{scheme}://{rest}"
        return dsn

    @staticmethod
    def _to_iso(value: Any) -> Any:
        if isinstance(value, datetime):
            return value.isoformat()
        return value

    def _get_conn(self) -> Connection | None:
        if self._conn is None or self._conn.closed:
            try:
                from agentportcore.engine.infrastructure.postgres.connection import psycopg_connect
                self._conn = psycopg_connect(self._dsn)
                self._conn.autocommit = True
                self._conn.row_factory = dict_row
            except Exception as exc:
                logger.debug(f"PlanPostgresRepository: connect failed ({exc})")
                self._conn = None
        return self._conn

    def is_available(self) -> bool:
        with self._lock:
            conn = self._get_conn()
            if conn is None:
                return False
            try:
                cur = conn.cursor()
                cur.execute(
                    "SELECT to_regclass('plans') AS plans_reg, to_regclass('plan_steps') AS steps_reg"
                )
                row = cur.fetchone()
                return row is not None and row["plans_reg"] is not None and row["steps_reg"] is not None
            except Exception as exc:
                logger.debug(f"PlanPostgresRepository.is_available failed: {exc}")
                return False

    def upsert_plan(self, plan_id: str, bare_dict: dict[str, Any]) -> bool:
        with self._lock:
            conn = self._get_conn()
            if conn is None:
                return False
            try:
                cur = conn.cursor()
                cur.execute(
                    _PLANS_UPSERT,
                    (
                        plan_id,
                        self._tenant_id,
                        bare_dict.get("status", "pending"),
                        bare_dict.get("plan_type"),
                        bare_dict.get("complexity_level"),
                        bare_dict.get("verify_step_id"),
                        json.dumps(bare_dict.get("waves", [])),
                        json.dumps(bare_dict.get("metadata") or {}),
                    ),
                )
                current_step_ids = []
                for step in bare_dict.get("steps", []):
                    step_id = step.get("step_id") or step.get("id") or f"step-{uuid.uuid4().hex[:12]}"
                    current_step_ids.append(step_id)
                    cur.execute(
                        _STEPS_UPSERT,
                        (
                            step_id,
                            plan_id,
                            self._tenant_id,
                            step.get("name"),
                            step.get("description"),
                            step.get("action"),
                            step.get("status", "pending"),
                            json.dumps(step.get("depends_on", [])),
                            step.get("wave", 0),
                            json.dumps(step.get("result") or {}),
                            json.dumps(step.get("metadata") or {}),
                        ),
                    )
                if current_step_ids:
                    cur.execute(
                        "DELETE FROM plan_steps WHERE plan_id = %s AND step_id <> ALL(%s)",
                        (plan_id, list(current_step_ids)),
                    )
                else:
                    cur.execute(_STEPS_DELETE, (plan_id,))
                return True
            except Exception as exc:
                logger.debug(f"PlanPostgresRepository.upsert_plan failed: {exc}")
                try:
                    conn.rollback()
                except Exception:
                    pass
                return False

    def delete_plan(self, plan_id: str) -> bool:
        with self._lock:
            conn = self._get_conn()
            if conn is None:
                return False
            try:
                cur = conn.cursor()
                cur.execute(_STEPS_DELETE, (plan_id,))
                cur.execute(_PLANS_DELETE, (plan_id,))
                return True
            except Exception as exc:
                logger.debug(f"PlanPostgresRepository.delete_plan failed: {exc}")
                return False

    def query_by_status(self, status: str, limit: int = 50, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        return self.list_plans(status=status, limit=limit, offset=offset)

    def list_plans(
        self,
        status: str | None = None,
        complexity: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        with self._lock:
            conn = self._get_conn()
            if conn is None:
                return [], 0
            try:
                cur = conn.cursor()
                conditions = ["p.tenant_id = %s"]
                params: list[Any] = [self._tenant_id]
                if status is not None:
                    conditions.append("p.status = %s")
                    params.append(status)
                if complexity is not None:
                    conditions.append("p.complexity_level = %s")
                    params.append(complexity)
                where = " AND ".join(conditions)
                cur.execute(f"SELECT COUNT(*) AS cnt FROM plans p WHERE {where}", params)
                count_row = cur.fetchone()
                total = int(count_row["cnt"]) if count_row is not None else 0
                cur.execute(
                    f"""
                    SELECT p.plan_id, p.status, p.complexity_level, p.plan_type,
                           p.created_at, p.updated_at,
                           COUNT(ps.step_id) AS n_steps
                    FROM plans p LEFT JOIN plan_steps ps USING(plan_id)
                    WHERE {where}
                    GROUP BY p.plan_id, p.status, p.complexity_level, p.plan_type,
                             p.created_at, p.updated_at
                    ORDER BY p.updated_at DESC
                    LIMIT %s OFFSET %s
                    """,
                    [*params, limit, offset],
                )
                rows = []
                for row in cur.fetchall():
                    item = dict(row)
                    item["created_at"] = self._to_iso(item.get("created_at"))
                    item["updated_at"] = self._to_iso(item.get("updated_at"))
                    rows.append(item)
                return rows, total
            except Exception as exc:
                logger.debug(f"PlanPostgresRepository.list_plans failed: {exc}")
                return [], 0

    def get_plan_detail(self, plan_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._get_conn()
            if conn is None:
                return None
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    SELECT plan_id, tenant_id, status, plan_type, complexity_level,
                           verify_step_id, waves, metadata, created_at, updated_at
                    FROM plans WHERE plan_id = %s AND tenant_id = %s
                    """,
                    (plan_id, self._tenant_id),
                )
                plan_row = cur.fetchone()
                if plan_row is None:
                    return None
                plan = dict(plan_row)
                plan["created_at"] = self._to_iso(plan.get("created_at"))
                plan["updated_at"] = self._to_iso(plan.get("updated_at"))

                cur.execute(
                    """
                    SELECT step_id, plan_id, agent, description, action, status,
                           depends_on, wave, result, metadata, created_at, updated_at
                    FROM plan_steps WHERE plan_id = %s AND tenant_id = %s
                    ORDER BY wave, step_id
                    """,
                    (plan_id, self._tenant_id),
                )
                steps = []
                for row in cur.fetchall():
                    step = dict(row)
                    step["created_at"] = self._to_iso(step.get("created_at"))
                    step["updated_at"] = self._to_iso(step.get("updated_at"))
                    steps.append(step)
                plan["steps"] = steps
                return plan
            except Exception as exc:
                logger.debug(f"PlanPostgresRepository.get_plan_detail failed: {exc}")
                return None

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None
