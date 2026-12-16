"""phase25_32_baseline_pgvector_timestamptz

Revision ID: 7a2086e8e70d
Revises: bootstrap_orm_base
Create Date: 2026-11-01 17:55:30.230844

本基线是迁移链的锚点标记, upgrade / downgrade 均为 no-op(pass):
实际建表由链根 bootstrap_orm_base 用 ORM metadata 幂等完成,
本文件仅承载 pgvector/timestamptz 阶段的版本占位与链顺序.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7a2086e8e70d'
down_revision: Union[str, Sequence[str], None] = "bootstrap_orm_base"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass