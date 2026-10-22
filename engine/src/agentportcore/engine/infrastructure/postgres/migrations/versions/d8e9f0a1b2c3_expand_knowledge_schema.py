"""expand knowledge schema

Revision ID: d8e9f0a1b2c3
Revises: c7d8e9f0a1b2
Create Date: 2026-10-15 13:00:00.000000

"""

revision = "d8e9f0a1b2c3"
down_revision = "c7d8e9f0a1b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    op.create_table(
        "knowledge_bases",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("kb_id", sa.String(64), unique=True, nullable=False, index=True),
        sa.Column("tenant_id", sa.String(64), index=True, nullable=False),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("embedding_model", sa.String(128)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )


def downgrade() -> None:
    from alembic import op

    op.drop_table("knowledge_bases")
