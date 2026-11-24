"""v39_checkpoint_deltas_table — Phase 17 DeltaCheckpoint 持久化表.

修复: /v1/supervisor/checkpoints/{run_id} 端点查询 agentportcore.checkpoint_deltas,
但该表此前无迁移创建 (原迁移 yb2g7u8srprx 丢失), 导致查询抛错被吞后回退内存存储,
内存无数据恒返回 latest_iter=-1, 端点始终 404.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "v39_checkpoint_deltas_table"
down_revision: Union[str, None] = "v38_reflection_wave_execution"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("CREATE SCHEMA IF NOT EXISTS agentportcore"))
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS agentportcore.checkpoint_deltas (
            run_id                    TEXT NOT NULL,
            iteration                 INTEGER NOT NULL,
            node_status_changes       JSONB,
            replan_patch_applied      BOOLEAN NOT NULL DEFAULT FALSE,
            replan_strategy           TEXT,
            supervisor_decision       TEXT,
            circuit_breaker_event     JSONB,
            execution_mode_snapshot   JSONB,
            elapsed_ms_at_snapshot    INTEGER NOT NULL DEFAULT 0,
            created_at                TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (run_id, iteration)
        )
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_checkpoint_deltas_run_iter
        ON agentportcore.checkpoint_deltas (run_id, iteration)
    """))


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("DROP INDEX IF EXISTS agentportcore.idx_checkpoint_deltas_run_iter"))
    conn.execute(text("DROP TABLE IF EXISTS agentportcore.checkpoint_deltas"))