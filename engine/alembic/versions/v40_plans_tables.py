"""v40_plans_tables — Plan 持久化表 plans / plan_steps.

修复: PlanPostgresRepository 读写 agentportcore.plans 与 agentportcore.plan_steps,
但这两张表此前无任何 alembic 迁移创建, 导致 PG 查询抛错被 logger.debug 吞掉后
恒返回空; 同时 DynamicPortBundle 未激活 _pg_repo, Plan 数据仅存内存, 进程重启即丢,
Dashboard /v1/admin/stats 的 plans_created 恒为 0.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "v40_plans_tables"
down_revision: Union[str, None] = "v39_checkpoint_deltas_table"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("CREATE SCHEMA IF NOT EXISTS agentportcore"))
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS agentportcore.plans (
            plan_id            TEXT NOT NULL PRIMARY KEY,
            tenant_id          TEXT NOT NULL,
            status             TEXT NOT NULL DEFAULT 'pending',
            plan_type          TEXT,
            complexity_level   TEXT,
            verify_step_id     TEXT,
            waves              JSONB NOT NULL DEFAULT '[]'::jsonb,
            metadata           JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS agentportcore.plan_steps (
            step_id      TEXT NOT NULL PRIMARY KEY,
            plan_id      TEXT NOT NULL,
            tenant_id    TEXT NOT NULL,
            agent        TEXT,
            description  TEXT,
            action       TEXT,
            status       TEXT NOT NULL DEFAULT 'pending',
            depends_on   JSONB NOT NULL DEFAULT '[]'::jsonb,
            wave         INTEGER NOT NULL DEFAULT 0,
            result       JSONB NOT NULL DEFAULT '{}'::jsonb,
            metadata     JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_plans_tenant_updated
        ON agentportcore.plans (tenant_id, updated_at DESC)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_plan_steps_plan_id
        ON agentportcore.plan_steps (plan_id)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_plan_steps_plan_wave
        ON agentportcore.plan_steps (plan_id, wave)
    """))


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("DROP INDEX IF EXISTS agentportcore.idx_plan_steps_plan_wave"))
    conn.execute(text("DROP INDEX IF EXISTS agentportcore.idx_plan_steps_plan_id"))
    conn.execute(text("DROP INDEX IF EXISTS agentportcore.idx_plans_tenant_updated"))
    conn.execute(text("DROP TABLE IF EXISTS agentportcore.plan_steps"))
    conn.execute(text("DROP TABLE IF EXISTS agentportcore.plans"))