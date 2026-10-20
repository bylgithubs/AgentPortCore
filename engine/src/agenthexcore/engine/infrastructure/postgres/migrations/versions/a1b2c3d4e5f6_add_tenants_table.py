"""tenants table and tenant_id backfill

Revision ID: a1b2c3d4e5f6
Revises: bbbad13ed06e
Create Date: 2026-10-15 12:00:00.000000

"""

revision = "a1b2c3d4e5f6"
down_revision = "bbbad13ed06e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    op.create_table(
        "tenants",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("tenant_id", sa.String(64), unique=True, index=True, nullable=False),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("plan", sa.String(32), nullable=False, server_default="free"),
        sa.Column("api_key_hash", sa.String(256), nullable=True),
        sa.Column("rate_limit_rpm", sa.Integer, nullable=False, server_default="60"),
        sa.Column("max_runs_concurrent", sa.Integer, nullable=False, server_default="10"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    conn = op.get_bind()
    conn.execute(
        sa.text(
            "INSERT INTO tenants (tenant_id, name, plan) VALUES ('default', 'Default Tenant', 'enterprise') "
            "ON CONFLICT (tenant_id) DO NOTHING"
        )
    )
    conn.commit()


def downgrade() -> None:
    from alembic import op

    op.drop_table("tenants")
