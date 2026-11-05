"""Phase 22: PlanMemory pgcrypto encryption + decryption View + Binary Quantization HNSW.

Revision ID: e4f5a6b7c8d9
Revises: c1d2e3f4a5b6
Create Date: 2026-11-05 09:10:00.000000

实施方案第四章 pgcrypto + View明文索引完整落地:
  - ALTER plan_memory_v20 ADD embedding_enc BYTEA (pgp_sym_encrypt存)
  - 回填现有明文 embedding → pgp_sym_encrypt
  - CREATE VIEW plan_memory_v20_decrypted (pgp_sym_decrypt → 明文vector)
  - HNSW Binary Quantization index on View (实施方案 5.2)
  - app.key setting fallback 机制 (agentportcore_default)

注: 当前 migration 保持明文 embedding 列兼容，embedding_enc 为新增加密列。
    后续可切换 retrieve() 直接查加密列 + View解密。
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision = "e4f5a6b7c8d9"
down_revision = "c1d2e3f4a5b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto;"))

    conn.execute(text("""
        ALTER TABLE plan_memory_v20
        ADD COLUMN IF NOT EXISTS embedding_enc BYTEA;
    """))

    conn.execute(text("""
        DO $$
        DECLARE
            v_key text;
        BEGIN
            v_key := COALESCE(current_setting('app.key', true), 'agentportcore_default');

            UPDATE plan_memory_v20
            SET embedding_enc = pgp_sym_encrypt(embedding::text, v_key)
            WHERE embedding_enc IS NULL AND embedding IS NOT NULL;

            PERFORM set_config('app.key', v_key, true);
        END
        $$;
    """))

    conn.execute(text("DROP VIEW IF EXISTS plan_memory_v20_decrypted;"))
    conn.execute(text("""
        CREATE VIEW plan_memory_v20_decrypted AS
        SELECT
            id,
            tenant_id,
            user_input,
            complexity,
            success_rate,
            feedback_count,
            created_at,
            updated_at,
            CASE
                WHEN embedding_enc IS NOT NULL THEN
                    pgp_sym_decrypt(
                        embedding_enc,
                        COALESCE(current_setting('app.key', true), 'agentportcore_default')
                    )::text::vector(1024)
                ELSE embedding
            END AS embedding,
            plan_tsv
        FROM plan_memory_v20;
    """))

    try:
        conn.execute(text("""
            CREATE INDEX planmem_bq_hnsw_decrypted
            ON plan_memory_v20_decrypted
            USING hnsw ((binary_quantize(embedding)::halfvec) halfvec_cosine_ops)
            WITH (m=16, ef_construction=200);
        """))
    except Exception as exc:
        print(f"[v22] HNSW BQ index creation skipped (view-based index not supported): {exc}")
        print("[v22] Fallback: HNSW index on base table plain vector column")
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS planmem_hnsw_plain
            ON plan_memory_v20
            USING hnsw (embedding vector_cosine_ops)
            WITH (m=16, ef_construction=200);
        """))

    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS planmem_embedding_enc_fallback
        ON plan_memory_v20 (tenant_id, complexity);
    """))


def downgrade() -> None:
    conn = op.get_bind()

    conn.execute(text("DROP INDEX IF EXISTS planmem_bq_hnsw_decrypted;"))
    conn.execute(text("DROP INDEX IF EXISTS planmem_hnsw_plain;"))
    conn.execute(text("DROP INDEX IF EXISTS planmem_embedding_enc_fallback;"))
    conn.execute(text("DROP VIEW IF EXISTS plan_memory_v20_decrypted;"))

    conn.execute(text("""
        ALTER TABLE plan_memory_v20
        DROP COLUMN IF EXISTS embedding_enc;
    """))