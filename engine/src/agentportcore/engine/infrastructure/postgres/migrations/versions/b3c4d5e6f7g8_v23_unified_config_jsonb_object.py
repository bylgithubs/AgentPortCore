"""Phase 23: unified_runtime_config / unified_config 改为单 JSONB 对象按分组嵌套.

Revision ID: v23_unified_config_jsonb_object
Revises: v22_production_modules_defaults
Create Date: 2026-11-07 12:00:00.000000

将原 (config_group, config_key, config_value) 多行结构
改为 (config_group, config_value) 单行结构, config_value 为该分组的完整嵌套 JSONB 对象.
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = "v23_unified_config_jsonb_object"
down_revision = "v22_production_modules_defaults"
branch_labels = None
depends_on = None


def _migrate_table(table: str) -> None:
    conn = op.get_bind()
    conn.execute(text(f"DROP TRIGGER IF EXISTS trig_{table}_change ON {table}"))
    conn.execute(text(f"DROP TABLE IF EXISTS {table}_v23"))
    conn.execute(text(f"""
        CREATE TABLE {table}_v23 (
            config_group    TEXT NOT NULL,
            config_value    JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            version         INTEGER NOT NULL DEFAULT 1,
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (config_group)
        )
    """))
    conn.execute(text(f"""
        INSERT INTO {table}_v23 (config_group, config_value, version)
        SELECT config_group,
               COALESCE(jsonb_object_agg(config_key, config_value), '{{}}'::jsonb) AS config_value,
               MAX(COALESCE(version, 1)) AS version
        FROM {table}
        GROUP BY config_group
    """))
    conn.execute(text(f"DROP TABLE {table}"))
    conn.execute(text(f"ALTER TABLE {table}_v23 RENAME TO {table}"))
    conn.execute(text(f"CREATE INDEX IF NOT EXISTS {table}_value_gin ON {table} USING GIN(config_value)"))
    conn.execute(text(f"""
        CREATE OR REPLACE FUNCTION notify_{table}_change() RETURNS trigger AS $$
        BEGIN
            PERFORM pg_notify('config_change',
                json_build_object('table', '{table}', 'group', COALESCE(NEW.config_group, OLD.config_group))::text);
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql
    """))
    conn.execute(text(f"""
        CREATE TRIGGER trig_{table}_change
            AFTER INSERT OR UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION notify_{table}_change()
    """))


def upgrade() -> None:
    _migrate_table("unified_runtime_config")
    _migrate_table("unified_config")


def downgrade() -> None:
    conn = op.get_bind()
    for table in ("unified_runtime_config", "unified_config"):
        conn.execute(text(f"DROP TRIGGER IF EXISTS trig_{table}_change ON {table}"))
        conn.execute(text(f"DROP TABLE IF EXISTS {table}_old"))
        conn.execute(text(f"""
            CREATE TABLE {table}_old (
                config_group    TEXT NOT NULL,
                config_key      TEXT NOT NULL,
                config_value    JSONB NOT NULL,
                version         INTEGER NOT NULL DEFAULT 1,
                updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (config_group, config_key)
            )
        """))
        conn.execute(text(f"""
            INSERT INTO {table}_old (config_group, config_key, config_value, version)
            SELECT config_group, key, value, version
            FROM {table}, jsonb_each(config_value)
        """))
        conn.execute(text(f"DROP TABLE {table}"))
        conn.execute(text(f"ALTER TABLE {table}_old RENAME TO {table}"))
