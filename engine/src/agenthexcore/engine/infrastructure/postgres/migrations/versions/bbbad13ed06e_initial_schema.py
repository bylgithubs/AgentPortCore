"""initial schema

Revision ID: bbbad13ed06e
Revises: None
Create Date: 2026-10-15 10:00:00.000000

"""

revision = "bbbad13ed06e"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    op.create_table(
        "sessions",
        sa.Column("session_id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), index=True, nullable=False, server_default="default"),
        sa.Column("uid", sa.String(128), index=True),
        sa.Column("thread_id", sa.String(128), index=True),
        sa.Column("metadata", sa.JSON, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "sandbox_runs",
        sa.Column("session_id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), index=True, nullable=False, server_default="default"),
        sa.Column("command", sa.Text, nullable=False),
        sa.Column("exit_code", sa.Integer),
        sa.Column("stdout", sa.Text),
        sa.Column("stderr", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )


def downgrade() -> None:
    from alembic import op

    op.drop_table("sandbox_runs")
    op.drop_table("sessions")
