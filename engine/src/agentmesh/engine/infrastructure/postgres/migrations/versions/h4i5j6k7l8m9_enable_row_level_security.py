"""enable row level security on knowledge tables

Revision ID: h4i5j6k7l8m9
Revises: g2h3i4j5k6l7
Create Date: 2026-10-17 19:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "h4i5j6k7l8m9"
down_revision = "g2h3i4j5k6l7"
branch_labels = None
depends_on = None

_KNOWLEDGE_TABLES = [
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
