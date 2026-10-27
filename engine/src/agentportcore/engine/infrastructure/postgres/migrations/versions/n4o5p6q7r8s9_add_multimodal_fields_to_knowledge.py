"""add_multimodal_fields_to_knowledge_file

Revision ID: n4o5p6q7r8s9
Revises: m2n3o4p5q6r7
Create Date: 2026-10-22

给 knowledge_files 表新增多模态字段（表不存在则跳过）。
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "n4o5p6q7r8s9"
down_revision = "m2n3o4p5q6r7"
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
    if not _table_exists(conn, "knowledge_files"):
        return
    op.add_column(
        "knowledge_files",
        sa.Column("mime_type", sa.String(128), nullable=True),
    )
    op.add_column(
        "knowledge_files",
        sa.Column("thumbnail_url", sa.String(1024), nullable=True),
    )


def downgrade() -> None:
    conn = op.get_bind()
    if not _table_exists(conn, "knowledge_files"):
        return
    op.drop_column("knowledge_files", "thumbnail_url")
    op.drop_column("knowledge_files", "mime_type")
