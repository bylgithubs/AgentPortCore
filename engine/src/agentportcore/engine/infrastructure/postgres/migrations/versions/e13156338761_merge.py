"""merge

Revision ID: e13156338761
Revises: yb2g7u8srprx, circuit_breaker_event_v1
Create Date: 2026-11-01 01:47:55.456495

AgentPortCore Migration Template:
  - psycopg.sql.Identifier 安全拼接 schema
  - 幂等 guard: IF NOT EXISTS / IF EXISTS
  - 对称 downgrade (COPY-PASTE upgrade 的反向操作)
  - 零业务导入: env.py 零 import AgentPortCore 代码
  - schema 自感知: search_path → agentportcore

"""
from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

# revision identifiers, used by Alembic.
revision: str = 'e13156338761'
down_revision: str | Sequence[str] | None = ('yb2g7u8srprx', 'circuit_breaker_event_v1')
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_SCHEMA = "agentportcore"


def upgrade() -> None:
    """Upgrade schema — 对称 downgrade 必须严格对应."""
    pass


def downgrade() -> None:
    """Downgrade schema — COPY-PASTE upgrade 的反向操作, 严格对称."""
    pass
