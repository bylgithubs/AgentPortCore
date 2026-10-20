"""reindex tasks and rls key unified

Revision ID: j0k1l2m3n4o5
Revises: h4i5j6k7l8m9
Create Date: 2026-10-18 10:00:00.000000

"""

revision = "j0k1l2m3n4o5"
down_revision = "h4i5j6k7l8m9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    conn = op.get_bind()
    conn.execute(sa.text("ALTER DATABASE CURRENT SET app.tenant_id = 'default'"))
    conn.commit()


def downgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    conn = op.get_bind()
    conn.execute(sa.text("ALTER DATABASE CURRENT RESET app.tenant_id"))
    conn.commit()
