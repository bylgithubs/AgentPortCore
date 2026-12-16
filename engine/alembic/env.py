"""Alembic Environment — 数据库迁移入口.

Migration revision ID 规范 (v1+):
  所有新 migration 必须使用 12 位 hex hash 作为 revision ID,
  格式: `hash_short_desc.py`, 例如: `a1b2c3d4e5f6_add_swarm_table.py`.
  创建命令: `alembic revision -m "add swarm table"`.

  历史遗留 revision 格式 (不修改, 仅参考):
  - 7a2086e8e70d — Phase 25 baseline (hash)
  - v20_swarm_pg — Swarm 种子数据 (STRING, 不可变)
  - 0f6a3b99ce6d — Swarm PG triggers (hash)
"""
from logging.config import fileConfig
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
# alembic/ 目录(含共享辅助 idempotent.py)由 alembic.ini 的 prepend_sys_path 注入,
# 对 heads/current/history/upgrade/downgrade 等所有命令统一生效.

from sqlalchemy import engine_from_config, pool, text
from alembic import context

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def _resolve_url() -> str:
    env_url = (
        os.environ.get("AGENTPORTCORE_DATABASE_URL")
        or os.environ.get("DATABASE_URL", "")
        or os.environ.get("AGENTPORTCORE_DB_URL", "")
    )
    if env_url:
        return env_url.replace("postgresql+asyncpg://", "postgresql+psycopg://")
    settings_url = config.get_main_option("sqlalchemy.url")
    return settings_url or "postgresql+psycopg://agentportcore:agentportcore@localhost:5432/agentportcore"


config.set_main_option("sqlalchemy.url", _resolve_url())


target_metadata = None


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        version_table_schema="agentportcore",
        version_table_pk="version_num",
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    app_key = os.environ.get("PG_APP_KEY", "")
    tenant = os.environ.get("PG_DEFAULT_TENANT", "global")
    pg_options = f"-c app.key={app_key} -c app.tenant_id={tenant}" if app_key else f"-c app.tenant_id={tenant}"

    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        connect_args={"options": pg_options},
    )
    with connectable.connect() as connection:
        connection.execute(text("CREATE SCHEMA IF NOT EXISTS agentportcore"))
        connection.execute(text("SET search_path TO agentportcore, public"))
        if app_key:
            connection.execute(text(f"SET app.key = '{app_key}'"))
        connection.execute(text(f"SET app.tenant_id = '{tenant}'"))
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            version_table_schema="agentportcore",
            version_table_pk="version_num",
        )
        with context.begin_transaction():
            context.run_migrations()
        connection.commit()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()