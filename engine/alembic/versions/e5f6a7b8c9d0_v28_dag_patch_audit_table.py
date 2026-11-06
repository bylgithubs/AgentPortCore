"""v28_dag_patch_audit_table — DagPlanPatchApplicator 审计 + ReflectionDatabase 持久化表.

创建:
  - agentportcore.dag_patch_audit: DAG 补丁应用审计日志
  - agentportcore.reflection_run_experience: RunExperience pgvector 持久化
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "e5f6a7b8c9d0"
down_revision: Union[str, None] = "d4e5f6a7b8c9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("CREATE SCHEMA IF NOT EXISTS agentportcore"))
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS agentportcore.dag_patch_audit (
            audit_id       TEXT PRIMARY KEY,
            run_id         TEXT NOT NULL,
            plan_version   TEXT,
            before_version INTEGER,
            after_version  INTEGER,
            source         TEXT,
            success        BOOLEAN NOT NULL DEFAULT FALSE,
            elapsed_ms     DOUBLE PRECISION,
            patch_reason   TEXT,
            error_msg      TEXT,
            timestamp      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_dag_patch_audit_run_id
        ON agentportcore.dag_patch_audit (run_id, timestamp DESC)
    """))
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS agentportcore.reflection_run_experience (
            run_id            TEXT PRIMARY KEY,
            user_query        TEXT,
            complexity_level  TEXT,
            initial_plan_json JSONB,
            success           BOOLEAN,
            final_plan_json   JSONB,
            total_latency_ms  DOUBLE PRECISION,
            embedding         vector(1536),
            created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_reflection_run_experience_created
        ON agentportcore.reflection_run_experience (created_at DESC)
    """))


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("DROP TABLE IF EXISTS agentportcore.reflection_run_experience"))
    conn.execute(text("DROP TABLE IF EXISTS agentportcore.dag_patch_audit"))