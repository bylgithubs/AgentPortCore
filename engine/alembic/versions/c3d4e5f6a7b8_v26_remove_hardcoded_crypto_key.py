"""Phase 26: 移除 pgcrypto 硬编码 fallback 密钥，强制 app.key 必须设置.

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-11-06 02:30:00.000000

安全修复:
  - 移除 plan_memory_v20_decrypted 视图中 COALESCE(..., 'agentportcore_default') 的硬编码 fallback
  - 当 app.key 未设置时，解密列返回 NULL（避免用公开密钥解密）
  - 检测已用默认密钥加密的数据，用真实密钥重新加密（如果 app.key 已设置）
  - 添加 check_app_key_set() 函数供连接层校验

背景:
  v22/v23 迁移中使用 COALESCE(current_setting('app.key', true), 'agentportcore_default')
  作为 fallback，导致 app.key 未设置时用公开的硬编码密钥加密，形同虚设。
  本迁移修复此安全缺陷。
"""
from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision = "c3d4e5f6a7b8"
down_revision = "b2c3d4e5f6a7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    app_key = os.environ.get("PG_APP_KEY", "")

    if app_key:
        conn.execute(text(f"SET app.key = '{app_key}'"))
        rows = conn.execute(text(
            "SELECT count(*) FROM plan_memory_v20 "
            "WHERE user_input_enc IS NOT NULL OR embedding_enc IS NOT NULL"
        )).fetchone()
        total = rows[0] if rows else 0
        print(f"[v26] app.key set, re-encrypting {total} rows with real key...")

        conn.execute(text("""
            DO $$
            DECLARE
                v_key text;
                v_default text := 'agentportcore_default';
                v_reenc int := 0;
            BEGIN
                v_key := current_setting('app.key', true);
                IF v_key IS NULL OR v_key = '' THEN
                    RAISE NOTICE 'app.key not set, skipping re-encryption';
                    RETURN;
                END IF;

                -- 尝试用默认密钥解密，如果成功说明是用默认密钥加密的，需要重新加密
                BEGIN
                    UPDATE plan_memory_v20
                    SET user_input_enc = pgp_sym_encrypt(
                        pgp_sym_decrypt(user_input_enc, v_default)::text,
                        v_key
                    )
                    WHERE user_input_enc IS NOT NULL;
                    GET DIAGNOSTICS v_reenc = ROW_COUNT;
                    RAISE NOTICE 're-encrypted user_input_enc: % rows', v_reenc;
                EXCEPTION WHEN OTHERS THEN
                    RAISE NOTICE 'user_input_enc already encrypted with non-default key or decrypt failed';
                END;

                BEGIN
                    UPDATE plan_memory_v20
                    SET embedding_enc = pgp_sym_encrypt(
                        pgp_sym_decrypt(embedding_enc, v_default)::text,
                        v_key
                    )
                    WHERE embedding_enc IS NOT NULL;
                    GET DIAGNOSTICS v_reenc = ROW_COUNT;
                    RAISE NOTICE 're-encrypted embedding_enc: % rows', v_reenc;
                EXCEPTION WHEN OTHERS THEN
                    RAISE NOTICE 'embedding_enc already encrypted with non-default key or decrypt failed';
                END;
            END
            $$;
        """))
    else:
        print("[v26] WARNING: PG_APP_KEY not set — encrypted columns will return NULL until app.key is configured")

    conn.execute(text("DROP VIEW IF EXISTS plan_memory_v20_decrypted;"))
    conn.execute(text("""
        CREATE VIEW plan_memory_v20_decrypted AS
        SELECT
            id,
            tenant_id,
            CASE
                WHEN user_input_enc IS NOT NULL AND current_setting('app.key', true) <> '' THEN
                    pgp_sym_decrypt(user_input_enc, current_setting('app.key', true))
                WHEN user_input_enc IS NULL THEN
                    user_input
                ELSE NULL
            END AS user_input,
            complexity,
            success_rate,
            feedback_count,
            created_at,
            updated_at,
            CASE
                WHEN embedding_enc IS NOT NULL AND current_setting('app.key', true) <> '' THEN
                    pgp_sym_decrypt(embedding_enc, current_setting('app.key', true))::text::vector(1024)
                WHEN embedding_enc IS NULL THEN
                    embedding
                ELSE NULL
            END AS embedding,
            plan_tsv
        FROM plan_memory_v20;
    """))

    conn.execute(text("""
        CREATE OR REPLACE FUNCTION check_app_key_set()
        RETURNS void AS $$
        BEGIN
            IF current_setting('app.key', true) = '' THEN
                RAISE EXCEPTION 'app.key is not set — pgcrypto encryption requires PG_APP_KEY';
            END IF;
        END;
        $$ LANGUAGE plpgsql;
    """))


def downgrade() -> None:
    conn = op.get_bind()

    conn.execute(text("DROP FUNCTION IF EXISTS check_app_key_set();"))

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