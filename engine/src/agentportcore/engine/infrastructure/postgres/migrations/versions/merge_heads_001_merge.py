"""merge two heads (no-op): m1n2o3p4q5r6 and n4o5p6q7r8s9

No-op merge point — two branches from l1m2n3o4p5q6 needed a merge head before further work.

Revision ID: merge_heads_001
Revises: m1n2o3p4q5r6, n4o5p6q7r8s9
Create Date: 2026-10-22 12:30:00.000000

"""
from alembic import op

revision = "merge_heads_001"
down_revision = ("m1n2o3p4q5r6", "n4o5p6q7r8s9")
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass