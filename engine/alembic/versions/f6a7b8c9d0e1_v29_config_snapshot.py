"""v29_config_snapshot — unified_runtime_config 版本快照表.

支持配置版本回滚（方案 10.8 灰度与回滚）:
  - snapshot: 变更前写入快照
  - rollback: 按 snapshot_id 恢复
  - auto-rollback: SLO 不达标连续 3 次自动回滚到上一快照
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "f6a7b8c9d0e1"
down_revision: Union[str, None] = "e5f6a7b8c9d0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("CREATE SCHEMA IF NOT EXISTS agentportcore"))
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS agentportcore.config_snapshot (
            snapshot_id    TEXT PRIMARY KEY,
            config_group   TEXT NOT NULL,
            config_key     TEXT NOT NULL,
            config_value   JSONB NOT NULL,
            version        INT NOT NULL DEFAULT 1,
            reason         TEXT,
            created_by     TEXT,
            created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_config_snapshot_group_key
        ON agentportcore.config_snapshot (config_group, config_key, created_at DESC)
    """))


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("DROP TABLE IF EXISTS agentportcore.config_snapshot"))