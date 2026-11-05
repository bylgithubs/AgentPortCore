#!/usr/bin/env python3
"""expand_plan_memory_partitions.py — 扩展 plan_memory_v20 HASH 分区数.

当 plan_memory_v20 单分区行数超阈值时, 扩展 HASH 分区数 (默认 16 → 32/64).

注意: HASH 分区扩展需要重建分区表 (CREATE TABLE ... PARTITION BY HASH),
本脚本自动完成:
  1. 重命名旧表为 plan_memory_v20_old
  2. 创建新分区表 (新分区数)
  3. 数据迁移 INSERT INTO ... SELECT
  4. 重建索引 + View + RLS
  5. 删除旧表

用法:
  python scripts/expand_plan_memory_partitions.py --dsn "postgresql://u:p@host/db" --partitions 32
"""
from __future__ import annotations

import argparse
import sys


def _get_current_partitions(dsn: str) -> int:
    import psycopg

    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT count(*) FROM pg_inherits
                WHERE inhparent = 'plan_memory_v20'::regclass
            """)
            return cur.fetchone()[0]


def _get_row_count(dsn: str) -> int:
    import psycopg

    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM plan_memory_v20")
            return cur.fetchone()[0]


def expand(dsn: str, target_partitions: int, dry_run: bool = True) -> None:
    current = _get_current_partitions(dsn)
    rows = _get_row_count(dsn)
    print(f"Current partitions: {current}, total rows: {rows:,}")
    print(f"Target partitions: {target_partitions}")

    if target_partitions <= current:
        print(f"⚠️  target ({target_partitions}) <= current ({current}), nothing to do.")
        return

    if dry_run:
        print("\n[DRY RUN] would execute:")
        print(f"  1. ALTER TABLE plan_memory_v20 RENAME TO plan_memory_v20_old")
        print(f"  2. CREATE TABLE plan_memory_v20 (...) PARTITION BY HASH (id)")
        print(f"  3. CREATE {target_partitions} partitions")
        print(f"  4. INSERT INTO plan_memory_v20 SELECT * FROM plan_memory_v20_old")
        print(f"  5. Rebuild indexes, view, RLS")
        print(f"  6. DROP TABLE plan_memory_v20_old")
        return

    import psycopg

    with psycopg.connect(dsn) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            print("\n[1/6] Renaming old table...")
            cur.execute("ALTER TABLE plan_memory_v20 RENAME TO plan_memory_v20_old")

            print(f"[2/6] Creating new partitioned table with {target_partitions} partitions...")
            cur.execute(f"""
                CREATE TABLE plan_memory_v20 (
                    id UUID PRIMARY KEY,
                    tenant_id TEXT NOT NULL DEFAULT 'global',
                    user_input JSONB NOT NULL,
                    user_input_enc BYTEA,
                    complexity TEXT NOT NULL,
                    embedding vector(1024),
                    embedding_enc BYTEA,
                    plan_tsv TSVECTOR,
                    success_rate REAL DEFAULT 0,
                    feedback_count INTEGER DEFAULT 0,
                    created_at TIMESTAMPTZ DEFAULT NOW(),
                    updated_at TIMESTAMPTZ DEFAULT NOW()
                ) PARTITION BY HASH (id);
            """)

            print("[3/6] Creating partitions...")
            for i in range(target_partitions):
                cur.execute(f"""
                    CREATE TABLE plan_memory_v20_p{i+1}
                    PARTITION OF plan_memory_v20
                    FOR VALUES WITH (MODULUS {target_partitions}, REMAINDER {i});
                """)

            print("[4/6] Migrating data...")
            cur.execute("""
                INSERT INTO plan_memory_v20 SELECT * FROM plan_memory_v20_old
            """)
            print(f"  Migrated {cur.rowcount:,} rows")

            print("[5/6] Rebuilding indexes, view, RLS...")
            cur.execute("""
                CREATE INDEX IF NOT EXISTS planmem_bq_hnsw ON plan_memory_v20
                USING hnsw ((binary_quantize(embedding)::halfvec) halfvec_cosine_ops)
                WITH (m=16, ef_construction=200);
            """)
            cur.execute("""
                CREATE INDEX IF NOT EXISTS planmem_tsv ON plan_memory_v20
                USING gin (plan_tsv);
            """)
            cur.execute("""
                ALTER TABLE plan_memory_v20 ENABLE ROW LEVEL SECURITY;
                DROP POLICY IF EXISTS tenant_isolation ON plan_memory_v20;
                CREATE POLICY tenant_isolation ON plan_memory_v20
                    USING (tenant_id = current_setting('app.tenant_id', true) OR tenant_id = 'global');
            """)
            cur.execute("""
                CREATE OR REPLACE VIEW plan_memory_v20_decrypted AS
                SELECT id, tenant_id,
                    CASE WHEN user_input_enc IS NOT NULL THEN
                        pgp_sym_decrypt(user_input_enc, COALESCE(current_setting('app.key', true), 'agentportcore_default'))
                    ELSE user_input END AS user_input,
                    complexity, success_rate, feedback_count, created_at, updated_at,
                    CASE WHEN embedding_enc IS NOT NULL THEN
                        pgp_sym_decrypt(embedding_enc, COALESCE(current_setting('app.key', true), 'agentportcore_default'))::text::vector(1024)
                    ELSE embedding END AS embedding,
                    plan_tsv
                FROM plan_memory_v20;
            """)

            print("[6/6] Dropping old table...")
            cur.execute("DROP TABLE plan_memory_v20_old")

    print(f"\n✅ Expansion complete: {current} → {target_partitions} partitions")


def main() -> None:
    parser = argparse.ArgumentParser(description="Expand plan_memory_v20 HASH partitions")
    parser.add_argument("--dsn", required=True, help="PostgreSQL DSN")
    parser.add_argument("--partitions", type=int, default=32, help="Target partition count")
    parser.add_argument("--execute", action="store_true", help="Actually execute (default dry-run)")
    args = parser.parse_args()

    expand(args.dsn, args.partitions, dry_run=not args.execute)


if __name__ == "__main__":
    main()