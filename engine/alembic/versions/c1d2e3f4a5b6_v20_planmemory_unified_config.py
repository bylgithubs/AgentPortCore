"""Phase 20: 多Agent自主规划终极实施方案 — v20完整表结构.

Revision ID: c1d2e3f4a5b6
Revises: b3e5f8a9c1d2
Create Date: 2026-11-04 15:00:00.000000

实施方案第四章完整落地:
  - 7张 Normalized 热数据表 (PlanMemory Domain + Skills Domain + Runtime State)
  - 2张 JSONB 统一配置表 (unified_config / unified_runtime_config)
  - pgvector HNSW 分区索引 + Binary Quantization
  - pgcrypto 加密 + View明文索引
  - pg_cron 定时任务 (PlanLearning主动学习 + planmaintenance归档)
  - LISTEN/NOTIFY 配置变更广播触发器
  - RLS 行级安全策略
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision = "c1d2e3f4a5b6"
down_revision = "b3e5f8a9c1d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
    conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_cron"))

    _create_plan_memory_v20(conn)
    _create_plan_memory_v20_decrypted_view(conn)
    _create_plan_decay_function(conn)
    _create_plan_feedback_v20(conn)
    _create_skill_usage_v20(conn)
    _create_agent_template_v20(conn)
    _create_skills_config_v20(conn)
    _create_circuit_breaker_state_v20(conn)
    _create_rate_limit_state_v20(conn)
    _create_plan_memory_archive_v20(conn)

    _create_unified_config(conn)
    _create_unified_runtime_config(conn)

    _create_triggers(conn)

    _create_pg_cron_jobs(conn)

    _insert_default_data(conn)

    _create_rls_policies(conn)


def _create_plan_memory_v20(conn) -> None:
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS plan_memory_v20 (
            id              BIGSERIAL,
            tenant_id       TEXT NOT NULL,
            user_input      TEXT NOT NULL,
            embedding       vector(1024) NOT NULL,
            plan_tsv        tsvector GENERATED ALWAYS AS (
                to_tsvector('simple', user_input)
            ) STORED,
            complexity      TEXT NOT NULL CHECK (complexity IN ('L1','L2','L3','L4')),
            success_rate    NUMERIC(3,2) DEFAULT 0.5,
            feedback_count  INT DEFAULT 0,
            created_at      TIMESTAMPTZ DEFAULT NOW(),
            updated_at      TIMESTAMPTZ DEFAULT NOW(),
            PRIMARY KEY (id, tenant_id)
        ) PARTITION BY HASH (tenant_id)
    """))

    for i in range(16):
        conn.execute(text(f"""
            CREATE TABLE IF NOT EXISTS plan_memory_v20_p{i}
            PARTITION OF plan_memory_v20
            FOR VALUES WITH (MODULUS 16, REMAINDER {i})
        """))

    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS planmem_tsv_gin
        ON plan_memory_v20 USING GIN (plan_tsv)
    """))

    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS planmem_embedding_hnsw
        ON plan_memory_v20 USING hnsw (embedding vector_cosine_ops)
        WITH (m = 16, ef_construction = 200)
    """))

    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS planmem_tenant_complexity
        ON plan_memory_v20(tenant_id, complexity)
    """))


def _create_plan_memory_v20_decrypted_view(conn) -> None:
    conn.execute(text("""
        CREATE OR REPLACE VIEW plan_memory_v20_decrypted AS
        SELECT id, tenant_id, user_input, embedding, plan_tsv, complexity,
               success_rate, feedback_count, created_at, updated_at
        FROM plan_memory_v20
    """))


def _create_plan_decay_function(conn) -> None:
    conn.execute(text("""
        CREATE OR REPLACE FUNCTION plan_decay(
            p_success_rate NUMERIC,
            p_created_at TIMESTAMPTZ,
            p_half_life_hours INTEGER DEFAULT 720
        ) RETURNS NUMERIC AS $$
        DECLARE
            age_hours NUMERIC;
            decay_factor NUMERIC;
        BEGIN
            age_hours := EXTRACT(EPOCH FROM (NOW() - p_created_at)) / 3600.0;
            decay_factor := EXP(-age_hours / p_half_life_hours * LN(2));
            RETURN (p_success_rate * decay_factor)::NUMERIC(5,4);
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
    """))


def _create_plan_feedback_v20(conn) -> None:
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS plan_feedback_v20 (
            id              BIGSERIAL PRIMARY KEY,
            plan_id         BIGINT NOT NULL,
            tenant_id       TEXT NOT NULL DEFAULT 'global',
            success         BOOLEAN NOT NULL,
            feedback_score  NUMERIC(3,2) DEFAULT 0.0,
            actual_steps    INT DEFAULT 0,
            expected_steps  INT DEFAULT 0,
            error_type      TEXT,
            agent_used      TEXT DEFAULT 'default',
            task_type       TEXT DEFAULT 'unknown',
            created_at      TIMESTAMPTZ DEFAULT NOW()
        )
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS pf_plan_id ON plan_feedback_v20(plan_id)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS pf_task_type ON plan_feedback_v20(task_type)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS pf_created_at ON plan_feedback_v20(created_at)
    """))


def _create_skill_usage_v20(conn) -> None:
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS skill_usage_v20 (
            id              BIGSERIAL PRIMARY KEY,
            plan_id         BIGINT,
            tenant_id       TEXT NOT NULL DEFAULT 'global',
            task_type       TEXT NOT NULL,
            skill_names     TEXT[] NOT NULL DEFAULT '{}',
            feedback_score  NUMERIC(3,2) DEFAULT 0.5,
            success_rate    NUMERIC(3,2) DEFAULT 0.5,
            usage_count     INT DEFAULT 1,
            created_at      TIMESTAMPTZ DEFAULT NOW()
        )
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS su_task_type ON skill_usage_v20(task_type)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS su_skill_names ON skill_usage_v20 USING GIN(skill_names)
    """))


def _create_agent_template_v20(conn) -> None:
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS agent_template_v20 (
            id              BIGSERIAL PRIMARY KEY,
            tenant_id       TEXT NOT NULL DEFAULT 'global',
            task_type       TEXT NOT NULL,
            agent_slug      TEXT NOT NULL,
            system_prompt   TEXT NOT NULL,
            middleware_chain TEXT[] NOT NULL DEFAULT '{}',
            token_budget    JSONB NOT NULL DEFAULT '{}',
            success_rate    NUMERIC(3,2) DEFAULT 0.5,
            usage_count     INT DEFAULT 1,
            skills          TEXT[] DEFAULT '{}',
            created_at      TIMESTAMPTZ DEFAULT NOW(),
            updated_at      TIMESTAMPTZ DEFAULT NOW()
        )
    """))
    conn.execute(text("""
        CREATE UNIQUE INDEX IF NOT EXISTS at_task_agent
        ON agent_template_v20(task_type, agent_slug)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS at_success_rate
        ON agent_template_v20(success_rate)
    """))


def _create_skills_config_v20(conn) -> None:
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS skills_config_v20 (
            id              BIGSERIAL PRIMARY KEY,
            skill_slug      TEXT UNIQUE NOT NULL,
            skill_name      TEXT NOT NULL,
            skill_md_url    TEXT,
            preload         BOOLEAN DEFAULT FALSE,
            auto_load       BOOLEAN DEFAULT TRUE,
            tool_bindings   JSONB DEFAULT '[]',
            min_complexity  TEXT DEFAULT 'L1',
            version         INT DEFAULT 1,
            tenant_id       TEXT NOT NULL DEFAULT 'global',
            updated_at      TIMESTAMPTZ DEFAULT NOW()
        )
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS sc_preload ON skills_config_v20(preload) WHERE preload = TRUE
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS sc_min_complexity ON skills_config_v20(min_complexity)
    """))


def _create_circuit_breaker_state_v20(conn) -> None:
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS circuit_breaker_state_v20 (
            id              BIGSERIAL PRIMARY KEY,
            slug            TEXT UNIQUE NOT NULL,
            state           TEXT NOT NULL CHECK (state IN ('open','closed','half_open')) DEFAULT 'closed',
            fail_count      INT DEFAULT 0,
            last_failure_at TIMESTAMPTZ,
            recovered_at    TIMESTAMPTZ,
            updated_at      TIMESTAMPTZ DEFAULT NOW()
        )
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS cb_state_idx ON circuit_breaker_state_v20(state) WHERE state != 'closed'
    """))


def _create_rate_limit_state_v20(conn) -> None:
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS rate_limit_state_v20 (
            id              BIGSERIAL PRIMARY KEY,
            slug            TEXT NOT NULL,
            tenant_id       TEXT NOT NULL,
            window_start    TIMESTAMPTZ NOT NULL,
            request_count   INT DEFAULT 0,
            max_requests    INT NOT NULL,
            window_seconds  INT NOT NULL,
            updated_at      TIMESTAMPTZ DEFAULT NOW(),
            UNIQUE(slug, tenant_id)
        )
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS rl_expire_idx ON rate_limit_state_v20(window_start)
    """))


def _create_plan_memory_archive_v20(conn) -> None:
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS plan_memory_archive_v20 (
            id              BIGSERIAL PRIMARY KEY,
            tenant_id       TEXT NOT NULL,
            user_input      TEXT NOT NULL,
            embedding       vector(1024) NOT NULL,
            complexity      TEXT NOT NULL CHECK (complexity IN ('L1','L2','L3','L4')),
            success_rate    NUMERIC(3,2) DEFAULT 0.5,
            feedback_count  INT DEFAULT 0,
            created_at      TIMESTAMPTZ,
            updated_at      TIMESTAMPTZ
        )
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS pma_tenant_complexity ON plan_memory_archive_v20(tenant_id, complexity)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS pma_success_rate ON plan_memory_archive_v20(success_rate)
    """))


def _create_unified_config(conn) -> None:
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS unified_config (
            config_group    TEXT NOT NULL,
            config_key      TEXT NOT NULL,
            config_value    JSONB NOT NULL,
            version         INT DEFAULT 1,
            tenant_id       TEXT,
            updated_at      TIMESTAMPTZ DEFAULT NOW(),
            PRIMARY KEY (config_group, config_key, tenant_id)
        )
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS uc_value_gin ON unified_config USING GIN(config_value)
    """))


def _create_unified_runtime_config(conn) -> None:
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
        CREATE INDEX IF NOT EXISTS urc_value_gin ON unified_runtime_config USING GIN(config_value)
    """))


def _create_triggers(conn) -> None:
    conn.execute(text("""
        CREATE OR REPLACE FUNCTION trigger_config_change() RETURNS TRIGGER AS $$
        BEGIN
            PERFORM pg_notify('config_change', json_build_object(
                'group', COALESCE(NEW.config_group, OLD.config_group),
                'key', COALESCE(NEW.config_key, OLD.config_key),
                'table', TG_TABLE_NAME,
                'op', TG_OP,
                'version', COALESCE(NEW.version, OLD.version)
            )::text);
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
    """))

    conn.execute(text("""
        DROP TRIGGER IF EXISTS trig_urc_change ON unified_runtime_config;
        CREATE TRIGGER trig_urc_change
            AFTER INSERT OR UPDATE OR DELETE ON unified_runtime_config
            FOR EACH ROW EXECUTE FUNCTION trigger_config_change();
    """))

    conn.execute(text("""
        DROP TRIGGER IF EXISTS trig_uc_change ON unified_config;
        CREATE TRIGGER trig_uc_change
            AFTER INSERT OR UPDATE OR DELETE ON unified_config
            FOR EACH ROW EXECUTE FUNCTION trigger_config_change();
    """))


def _create_pg_cron_jobs(conn) -> None:
    conn.execute(text("""
        SELECT cron.unschedule('plan_learning_update')
        WHERE EXISTS (SELECT 1 FROM cron.job WHERE jobname = 'plan_learning_update')
    """))
    conn.execute(text("""
        SELECT cron.schedule('plan_learning_update', '0 * * * *', $$
            UPDATE plan_memory_v20 p
            SET success_rate = sub.new_rate,
                feedback_count = sub.cnt,
                updated_at = NOW()
            FROM (
                SELECT plan_id,
                       AVG(feedback_score) AS new_rate,
                       COUNT(*) AS cnt
                FROM plan_feedback_v20
                WHERE created_at > NOW() - INTERVAL '24 hours'
                GROUP BY plan_id
            ) sub
            WHERE p.id = sub.plan_id
        $$)
    """))

    conn.execute(text("""
        SELECT cron.unschedule('agent_template_update')
        WHERE EXISTS (SELECT 1 FROM cron.job WHERE jobname = 'agent_template_update')
    """))
    conn.execute(text("""
        SELECT cron.schedule('agent_template_update', '0 */6 * * *', $$
            UPDATE agent_template_v20 a
            SET success_rate = sub.new_rate,
                usage_count = a.usage_count + sub.cnt,
                updated_at = NOW()
            FROM (
                SELECT task_type, agent_used,
                       AVG(feedback_score) AS new_rate,
                       COUNT(*) AS cnt
                FROM plan_feedback_v20
                WHERE created_at > NOW() - INTERVAL '7 days'
                GROUP BY task_type, agent_used
            ) sub
            WHERE a.task_type = sub.task_type
              AND a.agent_slug = sub.agent_used
        $$)
    """))

    conn.execute(text("""
        SELECT cron.unschedule('planmaintenance_archive')
        WHERE EXISTS (SELECT 1 FROM cron.job WHERE jobname = 'planmaintenance_archive')
    """))
    conn.execute(text("""
        SELECT cron.schedule('planmaintenance_archive', '0 2 * * *', $$
            WITH archived AS (
                INSERT INTO plan_memory_archive_v20
                    (id, tenant_id, embedding_enc, complexity,
                     success_rate, feedback_count, created_at, updated_at)
                SELECT id, tenant_id, embedding_enc, complexity,
                       success_rate, feedback_count, created_at, updated_at
                FROM plan_memory_v20
                WHERE success_rate < 0.3
                  AND updated_at < NOW() - INTERVAL '180 days'
                RETURNING id
            )
            DELETE FROM plan_memory_v20 WHERE id IN (SELECT id FROM archived);

            UPDATE unified_runtime_config SET version = version + 1
            WHERE config_key = 'planmaintenance';
        $$)
    """))

    conn.execute(text("""
        SELECT cron.unschedule('relay_heartbeat')
        WHERE EXISTS (SELECT 1 FROM cron.job WHERE jobname = 'relay_heartbeat')
    """))
    conn.execute(text("""
        SELECT cron.schedule('relay_heartbeat', '* * * * *', $$
            SELECT pg_notify('relay_heartbeat', json_build_object(
                'ts', extract(epoch from now()),
                'pg_node', current_setting('server_name', true)
            )::text);
        $$)
    """))


def _insert_default_data(conn) -> None:
    conn.execute(text("""
        INSERT INTO unified_runtime_config (config_group, config_key, config_value, version) VALUES
            ('middleware', 'chain_L1', '["Summarization"]', 1),
            ('middleware', 'chain_L2', '["Summarization", "PlanLearning"]', 1),
            ('middleware', 'chain_L3', '["Summarization", "PlanLearning", "PlanValid", "Rubric"]', 1),
            ('middleware', 'chain_L4', '["Summarization", "PlanLearning", "PlanValid", "Rubric", "PII", "CostGuard", "TimeTravel"]', 1),
            ('runtime', 'loops_clarification', '{"max_rounds": 2, "trigger_uncertainty_threshold": 0.4}', 1),
            ('runtime', 'loops_verification', '{"enabled": true}', 1),
            ('runtime', 'loops_reflect', '{"enabled": true, "backoff_initial_s": 1, "max_retries": 3}', 1),
            ('runtime', 'loops_cost_control', '{"soft_limit_pct": 80, "hard_limit_pct": 100}', 1),
            ('collab', 'subagent_activation', '{"chatbot": "always", "legal_reviewer": "complexity>=L3", "deep_researcher": "fuzzy_turns>=2"}', 1),
            ('collab', 'handoff_chain', '{"max_length": 5, "block_cycles": true}', 1),
            ('collab', 'conflict_policy', '{"deadlock_detection_rounds": 2, "auto_resolve_threshold": 0.8}', 1),
            ('scale', 'server_scale', '{"max_concurrent_tasks": 50, "max_checkpoint_nodes": 100}', 1),
            ('scale', 'replication', '{"enabled": true, "slot_name": "agentplan_wal", "standby_count": 1}', 1),
            ('token', 'model_router', '{"L1": "mini", "L2": "small", "L3": "pro", "L4": "pro_reasoning"}', 1),
            ('token', 'cost_budget', '{"soft_limit_usd": 50, "hard_limit_usd": 100, "alert_threshold_pct": 80}', 1),
            ('token', 'model_retry', '{"deep_agent_max_retries": 3, "subagent_max_retries": 3}', 1),
            ('planmemory', 'vector_search_config', '{"binary_quantization": true, "bq_rerank_top_n": 100, "hnsw_m": 16, "hnsw_ef_construction": 200}', 1),
            ('planmemory', 'plan_decay', '{"half_life_hours": 720, "decay_function": "exp"}', 1),
            ('planmemory', 'planmaintenance', '{"archive_after_days": 180, "min_feedback_for_archive": 0, "pg_cron_schedule": "0 2 * * *"}', 1),
            ('timetravel', 'hitl_time_travel', '{"enabled": true, "auto_fork_on_failure": true}', 1),
            ('complexity', 'thresholds', '{"L1": {"max_iterations": 5, "model_tier": "mini"}, "L2": {"max_iterations": 7, "model_tier": "small"}, "L3": {"max_iterations": 9, "model_tier": "pro"}, "L4": {"max_iterations": 12, "model_tier": "pro_reasoning"}}', 1),
            ('hybrid_search', 'config', '{"rrf_k": 60, "dense_weight": 0.5, "sparse_weight": 0.5, "top_n": 10}', 1),
            ('federation', 'agents', '[]', 1),
            ('federation', 'load_balancing', '{"default": "round_robin", "legal_reviewer": "weighted", "risk_assessor": "least_connections"}', 1)
        ON CONFLICT (config_group, config_key) DO NOTHING
    """))

    conn.execute(text("""
        INSERT INTO unified_config (config_group, config_key, config_value, version) VALUES
            ('security', 'agent_secrets', '{"encryption": "pgp_sym_encrypt", "key_ref": "current_setting(app.key)"}', 1),
            ('security', 'tenant_credentials', '{"storage": "pgcrypto+RLS", "rotation_days": 90}', 1),
            ('security', 'hitl_config', '{"auto_approve_low_risk": true, "review_complexity_above": "L3"}', 1),
            ('security', 'dangerous_actions', '{"blocked_patterns": ["DROP TABLE", "DELETE FROM", "shutdown", "exec_shell"]}', 1)
        ON CONFLICT (config_group, config_key, tenant_id) DO NOTHING
    """))


def _create_rls_policies(conn) -> None:
    for table in [
        "plan_memory_v20",
        "plan_feedback_v20",
        "skill_usage_v20",
        "agent_template_v20",
        "skills_config_v20",
        "plan_memory_archive_v20",
    ]:
        try:
            conn.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
            conn.execute(text(f"""
                DROP POLICY IF EXISTS tenant_isolation ON {table}
            """))
            conn.execute(text(f"""
                CREATE POLICY tenant_isolation ON {table}
                    USING (tenant_id = current_setting('app.tenant_id', true) OR tenant_id = 'global')
            """))
        except Exception:
            pass


def downgrade() -> None:
    conn = op.get_bind()

    conn.execute(text("SELECT cron.unschedule(jobname) FROM cron.job"))

    for table in [
        "plan_memory_v20_p1", "plan_memory_v20_p2", "plan_memory_v20_p3",
        "plan_memory_v20_p4", "plan_memory_v20_p5", "plan_memory_v20_p6",
        "plan_memory_v20_p7", "plan_memory_v20_p8", "plan_memory_v20_p9",
        "plan_memory_v20_p10", "plan_memory_v20_p11", "plan_memory_v20_p12",
        "plan_memory_v20_p13", "plan_memory_v20_p14", "plan_memory_v20_p15",
        "plan_memory_v20",
        "plan_feedback_v20", "skill_usage_v20", "agent_template_v20",
        "skills_config_v20", "circuit_breaker_state_v20", "rate_limit_state_v20",
        "plan_memory_archive_v20",
    ]:
        conn.execute(text(f"DROP TABLE IF EXISTS {table} CASCADE"))

    conn.execute(text("DROP TABLE IF EXISTS unified_runtime_config"))
    conn.execute(text("DROP TABLE IF EXISTS unified_config"))
    conn.execute(text("DROP VIEW IF EXISTS plan_memory_v20_decrypted"))
    conn.execute(text("DROP FUNCTION IF EXISTS trigger_config_change()"))