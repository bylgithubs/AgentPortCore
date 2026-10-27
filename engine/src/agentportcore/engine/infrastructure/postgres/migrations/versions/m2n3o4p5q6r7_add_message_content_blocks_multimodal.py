"""add_message_content_blocks_multimodal

Revision ID: m2n3o4p5q6r7
Revises: l1m2n3o4p5q6
Create Date: 2026-10-22 00:00:00.000000

"""

from alembic import op
import sqlalchemy as sa


revision = "m2n3o4p5q6r7"
down_revision = "l1m2n3o4p5q6"
branch_labels = None
depends_on = None


def _table_exists(conn, name: str) -> bool:
    row = conn.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = :n AND table_schema = 'public')"),
        {"n": name},
    ).scalar()
    return bool(row)


def upgrade() -> None:
    conn = op.get_bind()
    if not _table_exists(conn, "messages"):
        return
    col_exists = conn.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'messages' AND column_name = 'content_blocks')")
    ).scalar()
    if col_exists:
        return
    op.add_column(
        "messages",
        sa.Column(
            "content_blocks",
            sa.JSON(),
            nullable=True,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )


def downgrade() -> None:
    conn = op.get_bind()
    if not _table_exists(conn, "messages"):
        return
    op.drop_column("messages", "content_blocks")
