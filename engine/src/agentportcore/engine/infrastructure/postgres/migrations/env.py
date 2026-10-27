from logging.config import fileConfig
import os as _os

from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = None


def _resolve_target_metadata():
    return None


def _resolve_sqlalchemy_url() -> str | None:
    """Resolve sqlalchemy.url with override priority.

    Priority (highest to lowest):
      1. `-x sqlalchemy.url=...` CLI argument (database.py subprocess 传的真实 URL)
      2. AGENTPORTCORE_DB_URL environment variable (k8s/docker-compose env injection)
      3. sqlalchemy.url in alembic.ini [alembic] section (硬编码 fallback)

    Returns the resolved url or None if nothing found.
    """
    x_args = context.get_x_argument(as_dictionary=True)
    if "sqlalchemy.url" in x_args and x_args["sqlalchemy.url"]:
        return x_args["sqlalchemy.url"]
    env_url = _os.environ.get("AGENTPORTCORE_DB_URL")
    if env_url:
        return env_url.replace("+asyncpg://", "+psycopg://").replace("+asyncpg", "+psycopg")
    return config.get_main_option("sqlalchemy.url")


def run_migrations_offline() -> None:
    url = _resolve_sqlalchemy_url()
    _meta = _resolve_target_metadata()
    global target_metadata
    target_metadata = _meta or target_metadata
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    _meta = _resolve_target_metadata()
    global target_metadata
    target_metadata = _meta or target_metadata

    _section = dict(config.get_section(config.config_ini_section, {}))
    _resolved_url = _resolve_sqlalchemy_url()
    if _resolved_url:
        _section["sqlalchemy.url"] = _resolved_url

    connectable = engine_from_config(
        _section,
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
