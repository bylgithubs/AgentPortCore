"""Phase 24: 审计哈希链 + 断点续跑 + 工具结果索引复用.

Revision ID: a1b2c3d4e5f6
Revises: f5a6b7c8d9e0
Create Date: 2026-11-06 09:00:00.000000

多Agent自主规划方案新增3张核心表:
  - audit_log: 审计哈希链防篡改（prev_hash + record_hash，只追加）
  - task_progress: 断点续跑状态追踪（thread_id + checkpoint_id + status）
  - tool_result_index: 工具结果语义+精确去重复用（call_hash + result_embedding HNSW）

配套:
  - 3张表 RLS 行级安全策略（对齐现有 app.tenant_id 模式）
  - unified_runtime_config seed 数据（灾备/灰度/租户限流）
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = "a1b2c3d4e5f6"
down_revision = "f5a6b7c8d9e0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    _create_audit_log(conn)
    _create_task_progress(conn)
    _create_tool_result_index(conn)
    _create_rls_policies(conn)

    row = conn.execute(text("""
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'unified_runtime_config'
          AND column_name = 'config_key'
        LIMIT 1
    """)).fetchone()
    if row is not None:
        _insert_seed_config(conn)


def _create_audit_log(conn) -> None:
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS audit_log (
            id            BIGSERIAL PRIMARY KEY,
            tenant_id     TEXT NOT NULL DEFAULT 'global',
            task_id       TEXT NOT NULL,
            agent_id      VARCHAR(64),
            action        VARCHAR(64) NOT NULL,
            payload       JSONB,
            prev_hash     VARCHAR(64),
            record_hash   VARCHAR(64) NOT NULL,
            created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))

    conn.execute(text("""
        CREATE RULE audit_log_no_update AS ON UPDATE TO audit_log DO INSTEAD NOTHING
    """))
    conn.execute(text("""
        CREATE RULE audit_log_no_delete AS ON DELETE TO audit_log DO INSTEAD NOTHING
    """))

    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_audit_tenant_task ON audit_log(tenant_id, task_id)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log(created_at)
    """))


def _create_task_progress(conn) -> None:
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS task_progress (
            id              BIGSERIAL PRIMARY KEY,
            tenant_id       TEXT NOT NULL DEFAULT 'global',
            task_id         TEXT NOT NULL,
            thread_id       VARCHAR(128) NOT NULL,
            checkpoint_id   VARCHAR(128),
            status          VARCHAR(32) NOT NULL DEFAULT 'running',
            current_node    VARCHAR(64),
            token_used      INT NOT NULL DEFAULT 0,
            started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            completed_at    TIMESTAMPTZ,
            UNIQUE (tenant_id, task_id)
        )
    """))

    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_task_progress_tenant_status
        ON task_progress(tenant_id, status)
    """))


def _create_tool_result_index(conn) -> None:
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS tool_result_index (
            id              BIGSERIAL PRIMARY KEY,
            tenant_id       TEXT NOT NULL DEFAULT 'global',
            tool_name       VARCHAR(128) NOT NULL,
            call_hash       VARCHAR(64) NOT NULL,
            result_embedding vector(1024),
            result_summary  TEXT,
            blob_ref        VARCHAR(256),
            success         BOOLEAN NOT NULL,
            token_cost      INT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            expires_at      TIMESTAMPTZ
        )
    """))

    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_tool_index_tenant
        ON tool_result_index(tenant_id, tool_name, call_hash)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_tool_index_embedding
        ON tool_result_index USING hnsw (result_embedding vector_cosine_ops)
        WITH (m = 16, ef_construction = 200)
    """))


def _create_rls_policies(conn) -> None:
    for table in ("audit_log", "task_progress", "tool_result_index"):
        conn.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))

    conn.execute(text("""
        DROP POLICY IF EXISTS tenant_isolation_insert ON audit_log
    """))
    conn.execute(text("""
        CREATE POLICY tenant_isolation_insert ON audit_log
            FOR INSERT WITH CHECK (
                tenant_id = current_setting('app.tenant_id', true)
                OR tenant_id = 'global'
            )
    """))
    conn.execute(text("""
        DROP POLICY IF EXISTS tenant_isolation_select ON audit_log
    """))
    conn.execute(text("""
        CREATE POLICY tenant_isolation_select ON audit_log
            FOR SELECT USING (
                tenant_id = current_setting('app.tenant_id', true)
                OR tenant_id = 'global'
            )
    """))

    conn.execute(text("""
        DROP POLICY IF EXISTS tenant_isolation ON task_progress
    """))
    conn.execute(text("""
        CREATE POLICY tenant_isolation ON task_progress
            FOR ALL USING (
                tenant_id = current_setting('app.tenant_id', true)
                OR tenant_id = 'global'
            )
    """))

    conn.execute(text("""
        DROP POLICY IF EXISTS tenant_isolation ON tool_result_index
    """))
    conn.execute(text("""
        CREATE POLICY tenant_isolation ON tool_result_index
            FOR ALL USING (
                tenant_id = current_setting('app.tenant_id', true)
                OR tenant_id = 'global'
            )
    """))


def _insert_seed_config(conn) -> None:
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS unified_runtime_config (
            config_group    TEXT NOT NULL,
            config_key      TEXT NOT NULL,
            config_value    JSONB NOT NULL,
            version         INT DEFAULT 1,
            updated_at      TIMESTAMPTZ DEFAULT NOW(),
            PRIMARY KEY (config_group, config_key)
        )
    """))

    conn.execute(text("""
        INSERT INTO unified_runtime_config (config_group, config_key, config_value, version) VALUES
            ('disaster_recovery', 'failover',
             '{"pg_rto_s": 300, "pg_rpo_s": 1, "redis_rto_s": 30, "worker_rto_s": 60}', 1),
            ('canary', 'deploy',
             '{"default_ratio": 0.05, "error_threshold": 0.05, "window_seconds": 300, "rollback_s": 5}', 1),
            ('tenant_rate_limit', 'tiers',
             '{"default": {"concurrent": 50, "qps": 100, "token_per_min": 50000},
               "premium": {"concurrent": 200, "qps": 500, "token_per_min": 200000}}', 1),
            ('tenant_rate_limit', 'degradation',
             '{"concurrent_exceed": "queue", "qps_exceed": "downgrade_model",
               "token_exceed": "quality_check"}', 1)
        ON CONFLICT (config_group, config_key) DO NOTHING
    """))


def downgrade() -> None:
    conn = op.get_bind()

    for table in ("audit_log", "task_progress", "tool_result_index"):
        conn.execute(text(f"DROP TABLE IF EXISTS {table} CASCADE"))

    conn.execute(text("""
        DELETE FROM unified_runtime_config
        WHERE config_group IN ('disaster_recovery', 'canary', 'tenant_rate_limit')
          AND config_key IN ('failover', 'deploy', 'tiers', 'degradation')
    """))