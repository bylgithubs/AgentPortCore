"""enable row level security on tenant-scoped tables

Revision ID: h4i5j6k7l8m9
Revises: g2h3i4j5k6l7
Create Date: 2026-10-17 19:30:00.000000

如果对应表不存在（尚未创建），跳过不阻断迁移链。
"""

revision = "h4i5j6k7l8m9"
down_revision = "g2h3i4j5k6l7"
branch_labels = None
depends_on = None

_TENANT_TABLES = [
    "sessions",
    "sandbox_runs",
    "conversations",
    "agent_runs",
    "messages",
    "agent_run_steps",
    "run_approval_requests",
    "run_webhook_subscriptions",
    "run_webhook_deliveries",
    "knowledge_bases",
    "knowledge_files",
    "knowledge_file_versions",
    "knowledge_chunks",
    "knowledge_chunk_versions",
    "knowledge_base_acls",
    "knowledge_ingest_tasks",
    "knowledge_reindex_tasks",
    "knowledge_graph_entities",
    "knowledge_graph_relations",
    "agent_skills",
]


def _table_exists(conn, table_name: str) -> bool:
    import sqlalchemy as sa

    row = conn.execute(
        sa.text(
            "SELECT EXISTS (SELECT FROM information_schema.tables WHERE table_name = :name AND table_schema = 'public')"
        ),
        {"name": table_name},
    ).scalar()
    return bool(row)


def upgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    conn = op.get_bind()

    for table in _TENANT_TABLES:
        if not _table_exists(conn, table):
            continue
        conn.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        conn.execute(
            sa.text(
                f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id = current_setting('app.tenant_id', true))"
            )
        )
        conn.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))


def downgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    conn = op.get_bind()
    for table in reversed(_TENANT_TABLES):
        if not _table_exists(conn, table):
            continue
        conn.execute(sa.text(f"DROP POLICY IF EXISTS tenant_isolation ON {table}"))
        conn.execute(sa.text(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"))
