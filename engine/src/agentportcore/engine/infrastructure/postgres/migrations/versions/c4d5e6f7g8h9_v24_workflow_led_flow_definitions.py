"""Phase 2 (Workflow-Led): flow_definitions 表.

Revision ID: v24_workflow_led_flow_definitions
Revises: v23_unified_config_jsonb_object
Create Date: 2026-11-15 12:00:00.000000

新增 flow_definitions 表，存储固定 DAG 模板（主 Workflow 骨架 + SOP 子流程），
支持运行时动态加载。
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = "v24_workflow_led_flow_definitions"
down_revision = "v23_unified_config_jsonb_object"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS flow_definitions (
            id              VARCHAR(128) PRIMARY KEY,
            flow_id         VARCHAR(128) NOT NULL,
            name            VARCHAR(256) NOT NULL DEFAULT '',
            description     TEXT NOT NULL DEFAULT '',
            version         VARCHAR(64) NOT NULL DEFAULT '1.0.0',
            status          VARCHAR(32) NOT NULL DEFAULT 'draft',
            start_node_id   VARCHAR(128) NOT NULL DEFAULT 'start',
            end_node_id     VARCHAR(128) NOT NULL DEFAULT 'end',
            metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
            nodes           JSONB NOT NULL DEFAULT '[]'::jsonb,
            edges           JSONB NOT NULL DEFAULT '[]'::jsonb,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_flow_id_version UNIQUE (flow_id, version)
        )
    """))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_flow_definitions_flow_id ON flow_definitions (flow_id)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_flow_definitions_status ON flow_definitions (status)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_flow_definitions_created_at ON flow_definitions (created_at)"))


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("DROP TABLE IF EXISTS flow_definitions"))
