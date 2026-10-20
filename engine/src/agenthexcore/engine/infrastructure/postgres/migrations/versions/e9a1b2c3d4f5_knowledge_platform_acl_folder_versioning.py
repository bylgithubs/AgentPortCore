"""knowledge platform acl folder versioning

Revision ID: e9a1b2c3d4f5
Revises: d8e9f0a1b2c3
Create Date: 2026-10-15 14:00:00.000000

"""

revision = "e9a1b2c3d4f5"
down_revision = "d8e9f0a1b2c3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    op.create_table(
        "knowledge_file_versions",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("tenant_id", sa.String(64), index=True, nullable=False),
        sa.Column("kb_id", sa.String(64), index=True, nullable=False),
        sa.Column("file_id", sa.String(64), index=True, nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("content_hash", sa.String(128)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )


def downgrade() -> None:
    from alembic import op

    op.drop_table("knowledge_file_versions")
