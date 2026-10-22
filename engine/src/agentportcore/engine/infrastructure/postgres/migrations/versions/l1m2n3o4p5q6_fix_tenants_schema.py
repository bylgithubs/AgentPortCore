"""fix tenants schema

Revision ID: l1m2n3o4p5q6
Revises: k1l2m3n4o5p6
Create Date: 2026-10-21 15:00:00.000000

Aligns alembic tenants table with SQLAlchemy TenantRecord model:
  - ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE
  - ADD COLUMN quota JSONB NOT NULL DEFAULT '{}'
  - ADD COLUMN usage JSONB NOT NULL DEFAULT '{}'
  - DROP COLUMN rate_limit_rpm        (model never had it)
  - DROP COLUMN max_runs_concurrent   (model never had it)
  - api_key_hash VARCHAR(256) -> VARCHAR(128)
"""

from __future__ import annotations

revision = "l1m2n3o4p5q6"
down_revision = "k1l2m3n4o5p6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    conn = op.get_bind()

    op.add_column("tenants", sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("TRUE")))
    op.add_column("tenants", sa.Column("quota", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.add_column("tenants", sa.Column("usage", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")))

    try:
        op.drop_column("tenants", "rate_limit_rpm")
    except Exception:
        pass
    try:
        op.drop_column("tenants", "max_runs_concurrent")
    except Exception:
        pass

    conn.execute(
        sa.text("ALTER TABLE tenants ALTER COLUMN api_key_hash TYPE VARCHAR(128) USING LEFT(api_key_hash, 128)")
    )


def downgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    op.add_column("tenants", sa.Column("rate_limit_rpm", sa.Integer(), nullable=False, server_default="60"))
    op.add_column("tenants", sa.Column("max_runs_concurrent", sa.Integer(), nullable=False, server_default="10"))
    op.drop_column("tenants", "is_active")
    op.drop_column("tenants", "quota")
    op.drop_column("tenants", "usage")
    op.alter_column("tenants", "api_key_hash", type_=sa.String(256))
