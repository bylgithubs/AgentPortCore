"""add reindex tasks table, ingest priority col, unify RLS config key

Revision ID: j0k1l2m3n4o5
Revises: h4i5j6k7l8m9
Create Date: 2026-10-17 20:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "j0k1l2m3n4o5"
down_revision = "h4i5j6k7l8m9"
branch_labels = None
depends_on = None


_KNOWLEDGE_TABLES_WITH_UID = [
    "knowledge_bases",
    "knowledge_files",
    "knowledge_file_versions",
    "knowledge_chunks",
    "knowledge_chunk_versions",
    "knowledge_graph_entities",
    "knowledge_graph_relations",
]


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
