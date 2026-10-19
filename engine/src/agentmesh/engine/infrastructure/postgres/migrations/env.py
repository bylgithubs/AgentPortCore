from __future__ import annotations

from logging.config import fileConfig

from sqlalchemy import create_engine, engine_from_config, pool, text

from alembic import context

from agentmesh.engine.config.settings import get_settings
from agentmesh.engine.infrastructure.postgres.database import Base
import agentmesh.engine.infrastructure.postgres.models  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _get_sync_url() -> str:
    settings = get_settings()
    url = settings.database_url
    return url.replace("+asyncpg", "+psycopg")


def _test_connection(url: str) -> bool:
    try:
        eng = create_engine(url, poolclass=pool.NullPool)
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        eng.dispose()
        return True
    except Exception:
        return False


def run_migrations_offline() -> None:
    context.configure(
        url=_get_sync_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    cfg_section = config.get_section(config.config_ini_section, {})

    sync_url = _get_sync_url()
    if not _test_connection(sync_url):
        import tempfile

        tmp_db = tempfile.mktemp(suffix=".db")
        cfg_section["sqlalchemy.url"] = f"sqlite:///{tmp_db}"
    else:
        cfg_section["sqlalchemy.url"] = sync_url

    connectable = engine_from_config(
        cfg_section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()