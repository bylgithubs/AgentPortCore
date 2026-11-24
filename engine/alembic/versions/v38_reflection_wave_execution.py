"""v38_reflection_wave_execution — Phase 27 ReflectionDatabase Wave 执行持久化表.

修复: dag_canvas /v3 端点与 /v1/supervisor/reflection/runs/{run_id}/waves 查询
agentportcore.reflection_wave_execution 表, 但该表此前无迁移创建, 导致 500.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "v38_reflection_wave_execution"
down_revision: Union[str, None] = "v37_cognitive_memory"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("CREATE SCHEMA IF NOT EXISTS agentportcore"))
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS agentportcore.reflection_wave_execution (
            wave_id         TEXT PRIMARY KEY,
            run_id          TEXT NOT NULL,
            wave_index      INTEGER NOT NULL DEFAULT 0,
            iteration       INTEGER NOT NULL DEFAULT 0,
            node_statuses   JSONB,
            avg_latency_ms  DOUBLE PRECISION,
            success         BOOLEAN NOT NULL DEFAULT FALSE,
            started_at      DOUBLE PRECISION,
            completed_at    DOUBLE PRECISION,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_reflection_wave_execution_run
        ON agentportcore.reflection_wave_execution (run_id, wave_index, iteration)
    """))


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("DROP INDEX IF EXISTS agentportcore.idx_reflection_wave_execution_run"))
    conn.execute(text("DROP TABLE IF EXISTS agentportcore.reflection_wave_execution"))