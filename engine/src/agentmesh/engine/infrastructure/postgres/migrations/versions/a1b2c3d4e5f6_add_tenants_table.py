"""add_tenants_table

Revision ID: a1b2c3d4e5f6
Revises: bbbad13ed06e
Create Date: 2026-10-16 21:00:00.000000

"""

from collections.abc import Sequence

revision: str = "a1b2c3d4e5f6"
down_revision: str | Sequence[str] | None = "bbbad13ed06e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
