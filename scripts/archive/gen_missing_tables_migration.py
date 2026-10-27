#!/usr/bin/env python3
"""Generate Alembic migration for 28 missing model tables from Base.metadata."""
from __future__ import annotations

import os
import sys

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://agentportcore:agentportcore@localhost:5432/agentportcore")
os.environ.setdefault("AGENTPORTCORE_DB_URL", os.environ["DATABASE_URL"])

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from agentportcore.engine.infrastructure.postgres.database import Base

ALEMBIC_CREATED = {
    "sessions", "sandbox_runs", "tenants",
    "knowledge_bases", "knowledge_file_versions", "knowledge_ingest_tasks",
    "plans", "plan_steps", "run_events",
    "agent_stats", "agent_memory_entries", "agent_procedural_entries",
    "agent_config_instances",
}


def _def(col) -> str:
    if col.primary_key:
        return ", primary_key=True"
    if col.server_default is not None:
        arg = getattr(col.server_default, "arg", None)
        if arg is not None:
            return f", server_default=sa.text({str(arg)!r})"
    return ""


def _render_column(col) -> str:
    ctype_str = str(col.type).lower()
    if "vector" in ctype_str:
        return f'sa.Column("{col.name}", postgresql.ARRAY(sa.Float()), nullable={col.nullable}{_def(col)})'

    ctype = col.type
    cls_name = type(ctype).__name__

    if isinstance(ctype, postgresql.JSONB) or ctype_str.startswith("jsonb"):
        return f'sa.Column("{col.name}", postgresql.JSONB, nullable={col.nullable}{_def(col)})'
    if isinstance(ctype, postgresql.JSON):
        return f'sa.Column("{col.name}", postgresql.JSON, nullable={col.nullable}{_def(col)})'

    if cls_name in ("VARCHAR", "String"):
        length = getattr(ctype, "length", None) or 255
        return f'sa.Column("{col.name}", sa.String({length}), nullable={col.nullable}{_def(col)})'
    if cls_name == "Text":
        return f'sa.Column("{col.name}", sa.Text(), nullable={col.nullable}{_def(col)})'
    if cls_name in ("INTEGER", "Integer"):
        return f'sa.Column("{col.name}", sa.Integer(), nullable={col.nullable}{_def(col)})'
    if cls_name in "BigInteger":
        return f'sa.Column("{col.name}", sa.BigInteger(), nullable={col.nullable}{_def(col)})'
    if cls_name in ("FLOAT", "Float"):
        return f'sa.Column("{col.name}", sa.Float(), nullable={col.nullable}{_def(col)})'
    if cls_name in ("BOOLEAN", "Boolean"):
        return f'sa.Column("{col.name}", sa.Boolean(), nullable={col.nullable}{_def(col)})'
    if cls_name in ("DATETIME", "DateTime"):
        return f'sa.Column("{col.name}", sa.DateTime(timezone=True), nullable={col.nullable}{_def(col)})'
    if cls_name in "Date":
        return f'sa.Column("{col.name}", sa.Date(), nullable={col.nullable}{_def(col)})'

    return f'sa.Column("{col.name}", sa.Text(), nullable={col.nullable}{_def(col)})'


def main() -> None:
    missing = sorted(set(Base.metadata.tables.keys()) - ALEMBIC_CREATED)
    print(f"📋 Missing tables to migrate: {len(missing)}")

    lines: list[str] = []
    dq = '"'
    lines.append('"""add all missing model tables (28)')
    lines.append("")
    lines.append("Revision ID: t1u2v3w4x5y6")
    lines.append("Revises: s1t2u3v4w5x6")
    lines.append("Create Date: 2026-10-27 00:00:00.000000")
    lines.append("")
    lines.append("Fill the model tables that were previously only created by SQLAlchemy create_all fallback.")
    lines.append("""" + "")
    lines.append("")
    lines.append("from __future__ import annotations")
    lines.append("")
    lines.append("from alembic import op")
    lines.append("import sqlalchemy as sa")
    lines.append("from sqlalchemy.dialects import postgresql")
    lines.append("")
    lines.append(f'revision = {dq}t1u2v3w4x5y6{dq}')
    lines.append(f'down_revision = {dq}s1t2u3v4w5x6{dq}')
    lines.append("branch_labels = None")
    lines.append("depends_on = None")
    lines.append("")
    lines.append("")
    lines.append("def upgrade() -> None:")

    for tname in missing:
        tbl = Base.metadata.tables[tname]
        lines.append(f"    op.create_table(")
        lines.append(f'        {dq}{tname}{dq},')

        for col in tbl.columns:
            lines.append(f"        {_render_column(col)},")

        lines.append(f"    )")

        for idx in tbl.indexes:
            if idx.name and idx.name.startswith("ix_"):
                col_list = ", ".join(f"{dq}{c}{dq}" for c in idx.columns.keys())
                lines.append(
                    f'    op.create_index({dq}{idx.name}{dq}, {dq}{tname}{dq}, [{col_list}], '
                    f'unique={idx.unique}, if_not_exists=True)'
                )

        lines.append("")

    lines.append("")
    lines.append("def downgrade() -> None:")
    for tname in reversed(missing):
        lines.append(f'    op.drop_table({dq}{tname}{dq}, if_exists=True)')

    out_path = (
        "engine/src/agentportcore/engine/infrastructure/postgres/migrations/versions/"
        "t1u2v3w4x5y6_add_missing_model_tables.py"
    )
    with open(out_path, "w") as f:
        f.write("\n".join(lines))

    import py_compile
    py_compile.compile(out_path, doraise=True)
    print(f"✅ Generated {out_path}")
    print(f"   {len(lines)} lines, covers {len(missing)} tables")


if __name__ == "__main__":
    main()