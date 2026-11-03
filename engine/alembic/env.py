from logging.config import fileConfig
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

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
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        connection.execute(text("CREATE SCHEMA IF NOT EXISTS agentportcore"))
        connection.execute(text("SET search_path TO agentportcore, public"))
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            version_table_schema="agentportcore",
            version_table_pk="version_num",
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()