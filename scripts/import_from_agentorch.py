"""AgentOrch → AgentPortCore 数据迁移脚本

用法:
    uv run python scripts/import_from_agentorch.py         --source postgresql+asyncpg://user:pwd@orch-host:5432/agentorch         --target postgresql+asyncpg://agentportcore:agentportcore@localhost:5432/agentportcore         --tenant acme-corp         --mode dry-run

导入策略（安全优先）：
  1. dry-run: 只打印将导入什么，不写任何数据
  2. conversations → sessions (tenant_id 批量注入)
  3. agent_runs → agent_runs (追加 tenant_id 列)
  4. knowledge_bases → knowledge_bases
  5. API keys 不迁移（重新生成，避免明文泄露）
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import sys

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine


def _fqtn(schema: str, table: str, dialect_name: str = "postgresql") -> str:
    """Fully-qualified table name, dialect-aware."""
    if dialect_name == "sqlite":
        return f'"{table}"'
    return f'"{schema}"."{table}"'


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()



async def _detect_schema(engine) -> str:
    """从 PostgreSQL search_path 动态解析实际业务 schema。"""
    try:
        async with engine.connect() as conn:
            row = (await conn.execute(sa.text("SELECT current_setting('search_path')"))).scalar()
            for s in [x.strip().strip('"') for x in row.split(',')]:
                if s in ('pg_catalog', 'information_schema'):
                    continue
                if s.startswith('$'):
                    cur_user = (await conn.execute(sa.text("SELECT current_user"))).scalar()
                    s = cur_user
                exists = (await conn.execute(
                    sa.text("SELECT 1 FROM pg_namespace WHERE nspname = :n"),
                    {"n": s},
                )).scalar()
                if exists:
                    return s
    except Exception:
        pass
    return "public"


async def _fetch_tables(engine, schema: str) -> list[str]:
    dialect = engine.dialect.name
    async with engine.connect() as conn:
        if dialect == "sqlite":
            result = await conn.execute(
                sa.text("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE '%agent%'")
            )
        else:
            result = await conn.execute(
                sa.text("SELECT tablename FROM pg_tables WHERE schemaname = :s AND tablename ILIKE '%agent%'"),
                {"s": schema},
            )
        return [r[0] for r in result]


async def _table_exists(engine, schema: str, table: str) -> bool:
    dialect = engine.dialect.name
    async with engine.connect() as conn:
        if dialect == "sqlite":
            row = (await conn.execute(
                sa.text("SELECT name FROM sqlite_master WHERE type='table' AND name=:t"),
                {"t": table},
            )).scalar()
        else:
            row = (await conn.execute(
                sa.text("SELECT 1 FROM pg_tables WHERE schemaname=:s AND tablename=:t LIMIT 1"),
                {"s": schema, "t": table},
            )).scalar()
        return row is not None


async def _count_table(engine, schema: str, table: str) -> int:
    if not await _table_exists(engine, schema, table):
        return 0
    dialect = engine.dialect.name
    fqtn = _fqtn(schema, table, dialect)
    async with engine.connect() as conn:
        result = await conn.execute(
            sa.text(f'SELECT COUNT(*) FROM {fqtn}')
        )
        return result.scalar() or 0


def _resolve_dsn(url: str | None, dsn_env: str | None, dsn_file: str | None, label: str) -> str:
    if url:
        return url
    if dsn_env:
        val = os.environ.get(dsn_env)
        if not val:
            raise SystemExit(f"Error: env var {dsn_env!r} not set for --{label}-dsn-env")
        return val
    if dsn_file:
        try:
            with open(dsn_file) as f:
                content = f.read().strip()
            if not content:
                raise SystemExit(f"Error: {label} DSN file {dsn_file!r} is empty")
            return content
        except OSError as exc:
            raise SystemExit(f"Error: cannot read {label} DSN file {dsn_file!r}: {exc}")
    raise SystemExit(
        f"Error: --{label} required. Use --{label} URL, --{label}-dsn-env ENV_VAR, or --{label}-dsn-file PATH"
    )


TABLE_PAIRS = [
    ("conversations", "sessions"),
    ("agent_runs", "agent_runs"),
]

COLUMN_MAPPINGS: dict[str, dict[str, str]] = {
    "conversations": {"conversation_id": "session_id"},
}



async def migrate(source_url: str, target_url: str, tenant: str, mode: str) -> int:
    src = create_async_engine(source_url)
    dst = create_async_engine(target_url)

    src_schema = await _detect_schema(src)
    dst_schema = await _detect_schema(dst)

    print("=== AgentOrch → AgentPortCore Migration ===")
    print(f"  Source : {source_url.split('@')[-1]}  (schema={src_schema})")
    print(f"  Target : {target_url.split('@')[-1]}  (schema={dst_schema})")
    print(f"  Tenant : {tenant}")
    print(f"  Mode   : {mode}")
    print()

    src_tables = await _fetch_tables(src, src_schema)
    dst_tables = await _fetch_tables(dst, dst_schema)
    print(f"Source tables ({len(src_tables)}): {src_tables}")
    print(f"Target tables ({len(dst_tables)}): {dst_tables}")
    print()

    total_imported = 0

    for src_tbl, dst_tbl in TABLE_PAIRS:
        _col_map = COLUMN_MAPPINGS.get(src_tbl, {})
        # 确定 pk 列 (源表首列 / 映射后目标首列)
        src_pk = next(iter(_col_map.keys())) if _col_map else None
        dst_pk = next(iter(_col_map.values())) if _col_map else src_pk
        src_count = await _count_table(src, src_schema, src_tbl)
        dst_count = await _count_table(dst, dst_schema, dst_tbl)
        print(f"[{src_tbl} → {dst_tbl}] source={src_count} target={dst_count}")

        if src_count == 0:
            print("  (source empty, skip)")
            continue

        src_fqtn = _fqtn(src_schema, src_tbl, src.dialect.name)
        async with src.connect() as sc:
            rows = (await sc.execute(sa.text(f'SELECT * FROM {src_fqtn} LIMIT 100000'))).mappings().all()
        # 应用列映射
        if _col_map:
            rows = [{_col_map.get(k, k): v for k, v in row.items()} for row in rows]

        print(f"  Batch import {len(rows)} rows with tenant_id='{tenant}'...")

        if mode == "dry-run":
            for i, row in enumerate(rows[:3]):
                print(f"  [{dst_tbl}] sample row {i}: id={row.get(src_pk, '?')}")
            if len(rows) > 3:
                print(f"  ... and {len(rows) - 3} more rows (dry-run)")
            total_imported += len(rows)
            continue

        async with dst.connect() as dc:
            for row in rows:
                col_names = [c for c in row]
                values = [row.get(c) for c in col_names]
                col_names_clean = []
                values_clean = []
                for c, v in zip(col_names, values):
                    col_names_clean.append(c)
                    values_clean.append(v)
                if "tenant_id" not in col_names_clean:
                    col_names_clean.append("tenant_id")
                    values_clean.append(tenant)

                placeholders = ", ".join([f":v{i}" for i in range(len(values_clean))])
                binds = {f"v{i}": v for i, v in enumerate(values_clean)}
                cols = ", ".join(col_names_clean)

                dst_fqtn = _fqtn(dst_schema, dst_tbl, dst.dialect.name)
                if dst.dialect.name == "sqlite":
                    _conflict_sql = f"INSERT OR IGNORE INTO {dst_fqtn} ({cols}) VALUES ({placeholders})"
                else:
                    _conflict_sql = f"INSERT INTO {dst_fqtn} ({cols}) VALUES ({placeholders}) ON CONFLICT ({dst_pk}) DO NOTHING"
                await dc.execute(sa.text(_conflict_sql), binds)
            await dc.commit()

        total_imported += len(rows)
        print(f"  ✅ Imported {len(rows)} rows → {dst_tbl}")

    await src.dispose()
    await dst.dispose()

    print()
    print(f"=== Migration Complete (mode={mode}) ===")
    print(f"  Total rows processed: {total_imported}")
    print(f"  Tenant injected:      {tenant}")
    if mode == "apply":
        print()
        print("⚠️  Post-migration steps (manual):")
        print("  1. make migration-up          # ensure RLS enabled")
        print("  2. Verify RLS isolation       # make chaos-test")
        print("  3. Regenerate API keys        # AgentTenant CRD")
    return total_imported


def main() -> int:
    p = argparse.ArgumentParser(description="AgentOrch → AgentPortCore data importer")
    p.add_argument("--source", help="AgentOrch source DB URL")
    p.add_argument("--source-dsn-env", help="Source DB env var name")
    p.add_argument("--source-dsn-file", help="Source DB DSN file path")
    p.add_argument("--target", help="AgentPortCore target DB URL")
    p.add_argument("--target-dsn-env", help="Target DB env var name")
    p.add_argument("--target-dsn-file", help="Target DB DSN file path")
    p.add_argument("--tenant", required=True, help="Target tenant_id for all imported rows")
    p.add_argument("--mode", choices=["dry-run", "apply"], default="dry-run")
    args = p.parse_args()

    src_url = _resolve_dsn(args.source, args.source_dsn_env, args.source_dsn_file, "source")
    dst_url = _resolve_dsn(args.target, args.target_dsn_env, args.target_dsn_file, "target")
    return asyncio.run(migrate(src_url, dst_url, args.tenant, args.mode))


if __name__ == "__main__":
    sys.exit(main())
