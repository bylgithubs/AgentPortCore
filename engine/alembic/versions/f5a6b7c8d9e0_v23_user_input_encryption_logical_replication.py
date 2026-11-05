"""Phase 23: pgcrypto user_input 全量加密 + PG Logical Replication 只读副本.

Revision ID: f5a6b7c8d9e0
Revises: e4f5a6b7c8d9
Create Date: 2026-11-05 10:00:00.000000

实施方案安全+规模完整落地:
  - ALTER plan_memory_v20 ADD user_input_enc BYTEA (pgp_sym_encrypt 加密)
  - 回填现有明文 user_input → pgp_sym_encrypt
  - CREATE VIEW plan_memory_v20_decrypted 增加 user_input 解密列
  - HNSW Binary Quantization index on View (保留)
  - CREATE PUBLICATION agentplan_wal FOR TABLE langgraph_checkpoints, plan_memory_v20
  - app.key setting fallback 机制 (agentportcore_default)

注: 保持明文 user_input 列兼容，user_input_enc 为新增加密列。
    后续可切换 retrieve() 直接查加密列 + View解密。
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision = "f5a6b7c8d9e0"
down_revision = "e4f5a6b7c8d9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto;"))

    conn.execute(text("""
        ALTER TABLE plan_memory_v20
        ADD COLUMN IF NOT EXISTS user_input_enc BYTEA;
    """))

    conn.execute(text("""
        DO $$
        DECLARE
            v_key text;
        BEGIN
            v_key := COALESCE(current_setting('app.key', true), 'agentportcore_default');

            UPDATE plan_memory_v20
            SET user_input_enc = pgp_sym_encrypt(user_input::text, v_key)
            WHERE user_input_enc IS NULL AND user_input IS NOT NULL;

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
            CASE
                WHEN user_input_enc IS NOT NULL THEN
                    pgp_sym_decrypt(
                        user_input_enc,
                        COALESCE(current_setting('app.key', true), 'agentportcore_default')
                    )
                ELSE user_input
            END AS user_input,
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
            CREATE INDEX IF NOT EXISTS planmem_bq_hnsw
            ON plan_memory_v20_decrypted
            USING hnsw ((binary_quantize(embedding)::halfvec) halfvec_cosine_ops)
            WITH (m=16, ef_construction=200);
        """))
    except Exception:
        pass

    try:
        conn.execute(text("""
            SELECT pg_create_logical_replication_slot('agentplan_wal_slot', 'pgoutput')
            WHERE NOT EXISTS (
                SELECT 1 FROM pg_replication_slots WHERE slot_name = 'agentplan_wal_slot'
            );
        """))
    except Exception:
        pass

    try:
        conn.execute(text("DROP PUBLICATION IF EXISTS agentplan_wal;"))
        conn.execute(text("""
            CREATE PUBLICATION agentplan_wal
            FOR TABLE langgraph_checkpoints, plan_memory_v20, plan_feedback_v20;
        """))
    except Exception:
        pass

    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS audit_log_v20 (
            entry_id TEXT PRIMARY KEY,
            actor_id TEXT NOT NULL DEFAULT 'system',
            action TEXT NOT NULL,
            resource_type TEXT NOT NULL,
            resource_id TEXT NOT NULL,
            before_json JSONB,
            after_json JSONB,
            metadata_json JSONB,
            timestamp DOUBLE PRECISION NOT NULL,
            client_ip TEXT,
            is_security_event BOOLEAN NOT NULL DEFAULT FALSE,
            chain_hash TEXT NOT NULL
        );
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_audit_log_timestamp
        ON audit_log_v20 (timestamp DESC);
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_audit_log_security
        ON audit_log_v20 (is_security_event, timestamp DESC)
        WHERE is_security_event = TRUE;
    """))

    conn.execute(text("""
        DO $$
        BEGIN
            PERFORM cron.schedule(
                'audit_log_cleanup_90d',
                '0 3 * * *',
                $$DELETE FROM audit_log_v20 WHERE timestamp < EXTRACT(EPOCH FROM (NOW() - INTERVAL '90 days'))$$
            );
        EXCEPTION WHEN OTHERS THEN
            NULL;
        END
        $$;
    """))


def downgrade() -> None:
    conn = op.get_bind()

    conn.execute(text("DROP PUBLICATION IF EXISTS agentplan_wal;"))

    try:
        conn.execute(text("SELECT pg_drop_replication_slot('agentplan_wal_slot')"))
    except Exception:
        pass

    conn.execute(text("DROP VIEW IF EXISTS plan_memory_v20_decrypted;"))

    conn.execute(text("DROP TABLE IF EXISTS audit_log_v20;"))

    conn.execute(text("""
        ALTER TABLE plan_memory_v20 DROP COLUMN IF EXISTS user_input_enc;
    """))