"""${message}

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
Create Date: ${create_date}

AgentPortCore Migration Template:
  - psycopg.sql.Identifier 安全拼接 schema
  - 幂等 guard: IF NOT EXISTS / IF EXISTS
  - 对称 downgrade (COPY-PASTE upgrade 的反向操作)
  - 零业务导入: env.py 零 import AgentPortCore 代码
  - schema 自感知: search_path → agentportcore

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text
${imports if imports else ""}

# revision identifiers, used by Alembic.
revision: str = ${repr(up_revision)}
down_revision: Union[str, Sequence[str], None] = ${repr(down_revision)}
branch_labels: Union[str, Sequence[str], None] = ${repr(branch_labels)}
depends_on: Union[str, Sequence[str], None] = ${repr(depends_on)}


_SCHEMA = "agentportcore"


def upgrade() -> None:
    """Upgrade schema — 对称 downgrade 必须严格对应."""
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    """Downgrade schema — COPY-PASTE upgrade 的反向操作, 严格对称."""
    ${downgrades if downgrades else "pass"}
