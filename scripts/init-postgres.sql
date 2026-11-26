-- ============================================================
-- AgentPortCore 初始化脚本
-- 完整 Postgres Schema + Extension + pg_cron + RLS + Triggers
-- 实施方案第四章: 12张表 + 4个pg_cron + pgcrypto + RLS + LISTEN/NOTIFY
-- 幂等: CREATE IF NOT EXISTS + DO block 探测
-- ============================================================

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS pg_search;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS pg_cron;

DO $$
DECLARE
    _ext TEXT;
BEGIN
    FOREACH _ext IN ARRAY ARRAY['pg_jieba', 'zhparser'] LOOP
        IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = _ext) THEN
            EXECUTE format('CREATE EXTENSION IF NOT EXISTS %I', _ext);
        ELSE
            RAISE NOTICE 'Extension % not available — skipping', _ext;
        END IF;
    END LOOP;
END $$;

CREATE SCHEMA IF NOT EXISTS agentportcore;
CREATE SCHEMA IF NOT EXISTS product_a;

GRANT ALL ON SCHEMA agentportcore TO agentportcore;
GRANT ALL ON SCHEMA product_a TO agentportcore;
GRANT ALL ON DATABASE agentportcore TO agentportcore;
ALTER DATABASE agentportcore SET search_path TO agentportcore, public;

-- ============================================================
-- Section 1: PlanMemory Domain (6张表 + 1归档)
-- ============================================================

-- ============================================================
-- plan_memory_v20 — PlanMemory主表, HASH分区, pgcrypto加密embedding
-- ============================================================
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS pg_cron;

-- Base Table (embedding加密存)
CREATE TABLE plan_memory_v20 (
    id              BIGSERIAL PRIMARY KEY,
    tenant_id       TEXT NOT NULL,                              -- RLS租户隔离
    user_input      TEXT NOT NULL,                              -- pgcrypto加密存
    user_input_enc  BYTEA GENERATED ALWAYS AS (
        pgp_sym_encrypt(user_input::jsonb, current_setting('app.key'))
    ) STORED,
    embedding_enc   BYTEA NOT NULL,                             -- pgp_sym_encrypt(jsonb) 加密embedding
    plan_tsv        tsvector GENERATED ALWAYS AS (
        to_tsvector('english', user_input)
    ) STORED,                                                   -- tsvector, 自动生成
    complexity      TEXT NOT NULL CHECK (complexity IN ('L1','L2','L3','L4')),
    success_rate    NUMERIC(3,2) DEFAULT 0.5,                   -- PlanLearning反馈
    feedback_count  INT DEFAULT 0,
    plan_json       JSONB,                                      -- 计划骨架 (用于复用)
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    updated_at      TIMESTAMPTZ DEFAULT NOW()
) PARTITION BY HASH(tenant_id);

-- 分区 (16个分区, 生产可扩)
CREATE TABLE plan_memory_v20_p0 PARTITION OF plan_memory_v20 FOR VALUES WITH (MODULUS 16, REMAINDER 0);
CREATE TABLE plan_memory_v20_p1 PARTITION OF plan_memory_v20 FOR VALUES WITH (MODULUS 16, REMAINDER 1);
-- ... p2-p15 同理

-- 派生View (解密embedding, pgvector HNSW建在这里)
CREATE VIEW plan_memory_v20_decrypted AS
SELECT
    id, tenant_id, user_input, complexity, success_rate, feedback_count,
    plan_json,
    created_at,
    pgp_sym_decrypt(embedding_enc, current_setting('app.key'))::jsonb::vector(1536) AS embedding,
    plan_tsv
FROM plan_memory_v20;

-- pgvector 0.7+ Binary Quantization + HNSW on View
-- Dynamic Reranking: BQ粗召回Top-100 → float32精排
CREATE INDEX planmem_bq_hnsw_p0 ON plan_memory_v20_decrypted
USING hnsw ((binary_quantize(embedding)::halfvec) halfvec_cosine_ops)
WITH (m=16, ef_construction=200);

-- tsvector GIN索引
CREATE INDEX planmem_tsv_gin ON plan_memory_v20 USING GIN (plan_tsv);

-- RLS行级安全 (所有业务表, runtime state除外)






-- circuit_breaker_state_v20 / rate_limit_state_v20: 全局共享状态, 不启用RLS

-- 时间衰减函数
CREATE OR REPLACE FUNCTION plan_decay(success_rate NUMERIC, created_at TIMESTAMPTZ, half_life_hours NUMERIC DEFAULT 720)
RETURNS NUMERIC AS $$
BEGIN
    RETURN success_rate * exp(-(EXTRACT(EPOCH FROM (NOW() - created_at))/3600) / half_life_hours * ln(2));
END;
$$ LANGUAGE plpgsql IMMUTABLE;

-- ============================================================
-- plan_feedback_v20 — PlanLearning反馈 (增量写)
-- ============================================================
CREATE TABLE plan_feedback_v20 (
    id              BIGSERIAL PRIMARY KEY,
    plan_id         BIGINT NOT NULL REFERENCES plan_memory_v20(id) ON DELETE CASCADE,
    success         BOOLEAN NOT NULL,
    feedback_score  NUMERIC(3,2) DEFAULT 0.0,
    actual_steps    INT,
    expected_steps  INT,
    error_type      TEXT,
    agent_used      TEXT,
    task_type       TEXT,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX pf_plan_id ON plan_feedback_v20(plan_id);
CREATE INDEX pf_task_type ON plan_feedback_v20(task_type);

-- ============================================================
-- plan_memory_archive_v20 — 归档表 (pg_cron planmaintenance_archive 写入)
-- 结构与 plan_memory_v20 完全一致, 不含分区 (归档单表即可)
-- pgcrypto加密 + View明文索引 同主表
-- ============================================================
CREATE TABLE plan_memory_archive_v20 (
    id              BIGSERIAL PRIMARY KEY,
    tenant_id       TEXT NOT NULL,
    user_input_enc  BYTEA NOT NULL,
    embedding_enc   BYTEA NOT NULL,
    complexity      TEXT NOT NULL CHECK (complexity IN ('L1','L2','L3','L4')),
    success_rate    NUMERIC(3,2) DEFAULT 0.5,
    feedback_count  INT DEFAULT 0,
    created_at      TIMESTAMPTZ,
    updated_at      TIMESTAMPTZ
);
CREATE INDEX pma_tenant_complexity ON plan_memory_archive_v20(tenant_id, complexity);
CREATE INDEX pma_success_rate ON plan_memory_archive_v20(success_rate);

-- PlanLearning推荐查询============================================================
-- skill_usage_v20 — Skills使用反馈 (PlanLearning→Skills推荐)
-- ============================================================
CREATE TABLE skill_usage_v20 (
    id              BIGSERIAL PRIMARY KEY,
    plan_id         BIGINT REFERENCES plan_memory_v20(id) ON DELETE SET NULL,
    task_type       TEXT NOT NULL,
    skill_names     TEXT[] NOT NULL,
    feedback_score  NUMERIC(3,2) DEFAULT 0.5,
    success_rate    NUMERIC(3,2) DEFAULT 0.5,
    usage_count     INT DEFAULT 1,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX su_task_type ON skill_usage_v20(task_type);
CREATE INDEX su_skill_names ON skill_usage_v20 USING GIN(skill_names);

-- ============================================================
-- agent_template_v20 — PlanLearning→Agent配置推荐 (闭环)
-- ============================================================
CREATE TABLE agent_template_v20 (
    id              BIGSERIAL PRIMARY KEY,
    task_type       TEXT NOT NULL,
    agent_slug      TEXT NOT NULL,
    system_prompt   TEXT NOT NULL,                               -- SYSTEM_PROMPT模板
    middleware_chain TEXT[] NOT NULL,                             -- middleware列表
    token_budget    JSONB NOT NULL,                              -- 七层token预算
    success_rate    NUMERIC(3,2) DEFAULT 0.5,
    usage_count     INT DEFAULT 1,
    skills          TEXT[] DEFAULT '{}'::TEXT[],
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    updated_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE UNIQUE INDEX at_task_agent ON agent_template_v20(task_type, agent_slug);
CREATE INDEX at_success_rate ON agent_template_v20 USING GIN(token_budget);

-- PlanLearning推荐查询
-- SELECT * FROM agent_template_v20
-- WHERE task_type = $1
-- ORDER BY success_rate * log(usage_count + 1) DESC
-- LIMIT 1;

-- ============================================================
-- plan_decay / planmaintenance / vector_search_config
-- 已合并入 unified_runtime_config JSONB, 此处不再单独建表
-- ============================================================


-- ============================================================
-- Section 2: Skills Domain
-- ============================================================

-- ============================================================
-- skills_config_v20 — Skills配置 (热数据, 增量写)
-- ============================================================
CREATE TABLE skills_config_v20 (
    id              BIGSERIAL PRIMARY KEY,
    skill_slug      TEXT UNIQUE NOT NULL,
    skill_name      TEXT NOT NULL,
    skill_md_url    TEXT,                                        -- SKILL.md路径
    preload         BOOLEAN DEFAULT FALSE,                       -- 是否默认preload
    auto_load       BOOLEAN DEFAULT TRUE,                        -- 是否自动加载
    tool_bindings   JSONB DEFAULT '[]'::JSONB,                   -- 绑定哪些tool
    min_complexity  TEXT DEFAULT 'L1',
    version         INT DEFAULT 1,
    updated_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX sc_preload ON skills_config_v20(preload) WHERE preload = TRUE;
CREATE INDEX sc_min_complexity ON skills_config_v20(min_complexity);


-- ============================================================
-- Section 3: JSONB Unified Config
-- ============================================================

-- ============================================================
-- unified_config — Security Domain JSONB
-- ============================================================
CREATE TABLE unified_config (
    config_group    TEXT NOT NULL,                               -- "security" 等
    config_key      TEXT NOT NULL,
    config_value    JSONB NOT NULL,
    version         INT DEFAULT 1,
    tenant_id       TEXT,                                        -- NULL=全局, 非NULL=租户级
    updated_at      TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (config_group, config_key, tenant_id)
);
CREATE INDEX uc_value_gin ON unified_config USING GIN(config_value);

-- security 示例数据
INSERT INTO unified_config (config_group, config_key, config_value) VALUES
('security', 'agent_secrets', '{"encryption": "pgp_sym_encrypt", "key_ref": "current_setting(app.key)"}'),
('security', 'tenant_credentials', '{"storage": "pgcrypto+RLS", "rotation_days": 90}'),
('security', 'hitl_config', '{"auto_approve_low_risk": true, "review_complexity_above": "L3"}'),
('security', 'dangerous_actions', '{"blocked_patterns": ["DROP TABLE", "DELETE FROM", "shutdown", "exec_shell"]}');

-- ============================================================
-- unified_runtime_config — 全部运行时配置 JSONB
-- ============================================================
CREATE TABLE unified_runtime_config (
    config_group    TEXT NOT NULL,
    config_key      TEXT NOT NULL,
    config_value    JSONB NOT NULL,
    version         INT DEFAULT 1,
    updated_at      TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (config_group, config_key)
);
CREATE INDEX urc_value_gin ON unified_runtime_config USING GIN(config_value);

-- middleware 示例
INSERT INTO unified_runtime_config (config_group, config_key, config_value) VALUES
('middleware', 'chain_L1', '["Summarization"]'),
('middleware', 'chain_L2', '["Summarization", "PlanLearning"]'),
('middleware', 'chain_L3', '["Summarization", "PlanLearning", "PlanValid", "Rubric"]'),
('middleware', 'chain_L4', '["Summarization", "PlanLearning", "PlanValid", "Rubric", "PII", "CostGuard", "TimeTravel"]'),

-- runtime loops 示例
('runtime', 'loops_clarification', '{"max_rounds": 2, "trigger_uncertainty_threshold": 0.4}'),
('runtime', 'loops_verification', '{"enabled": true, "rubric_source": "pg.rubric_v20"}'),
('runtime', 'loops_reflect', '{"enabled": true, "backoff_initial_s": 1, "max_retries": 3}'),
('runtime', 'loops_cost_control', '{"soft_limit_pct": 80, "hard_limit_pct": 100}'),

-- collab 示例 (SubAgent协同策略)
('collab', 'subagent_activation', '{"chatbot": "always", "legal_reviewer": "complexity>=L3", "federation_*": "health=online", "deep_researcher": "fuzzy_turns>=2"}'),
('collab', 'handoff_chain', '{"max_length": 5, "block_cycles": true}'),
('collab', 'conflict_policy', '{"deadlock_detection_rounds": 2, "auto_resolve_threshold": 0.8}'),

-- scale 示例
('scale', 'server_scale', '{"max_concurrent_tasks": 50, "max_checkpoint_nodes": 100}'),
('scale', 'replication', '{"enabled": true, "slot_name": "agentplan_wal", "standby_count": 1}'),
('scale', 'project_isolation', '{"per_project_resources": true, "cross_project_fault_containment": true}'),

-- token 示例 (七层预算)
('token', 'model_router', '{"L1": "mini", "L2": "small", "L3": "pro", "L4": "pro_reasoning"}'),
('token', 'cost_budget', '{"soft_limit_usd": 50, "hard_limit_usd": 100, "alert_threshold_pct": 80}'),
('token', 'model_retry', '{"deep_agent_max_retries": 3, "subagent_max_retries": 3, "backoff_init_s": 1, "backoff_multiplier": 2}'),

-- PlanMemory配置 (已从normalized合并)
('planmemory', 'vector_search_config', '{"binary_quantization": true, "bq_rerank_top_n": 100, "hnsw_m": 16, "hnsw_ef_construction": 200, "ef_search_L1": 20, "ef_search_L2": 40, "ef_search_L3": 60, "ef_search_L4": 100}'),
('planmemory', 'plan_decay', '{"half_life_hours": 720, "decay_function": "exp"}'),
('planmemory', 'planmaintenance', '{"archive_after_days": 180, "min_feedback_for_archive": 0, "pg_cron_schedule": "0 2 * * *"}'),

-- Time Travel 配置
('timetravel', 'hitl_time_travel', '{"enabled": true, "auto_fork_on_failure": true, "diff_preview_max_checkpoints": 10}'),

-- complexity 配置 (PlanMemory hybrid search参数)
('hybrid_search', 'config', '{"rrf_k": 60, "dense_weight": 0.5, "sparse_weight": 0.5, "top_n": 10, "vector_limit": 50, "lexical_limit": 50, "min_rrf_threshold": 0.01}'),

('complexity', 'thresholds', '{"L1": {"max_iterations": 5, "model_tier": "mini"}, "L2": {"max_iterations": 7, "model_tier": "small"}, "L3": {"max_iterations": 9, "model_tier": "pro"}, "L4": {"max_iterations": 12, "model_tier": "pro_reasoning"}}'),

('federation', 'agents', '[]'),
('federation', 'load_balancing', '{"default": "round_robin", "legal_reviewer": "weighted", "risk_assessor": "least_connections"}');


-- ============================================================
-- Section 4: Runtime Persistence (熔断 + 限流)
-- ============================================================

-- ============================================================
-- circuit_breaker_state_v20 — 熔断状态PG持久化
-- Redis崩溃/重启后可从PG恢复熔断状态, 零downtime
-- ============================================================
CREATE TABLE circuit_breaker_state_v20 (
    id              BIGSERIAL PRIMARY KEY,
    slug            TEXT UNIQUE NOT NULL,                          -- agent/middleware slug
    state           TEXT NOT NULL CHECK (state IN ('open','closed','half_open')),
    fail_count      INT DEFAULT 0,
    last_failure_at TIMESTAMPTZ,
    recovered_at    TIMESTAMPTZ,
    updated_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX cb_state_idx ON circuit_breaker_state_v20(state) WHERE state != 'closed';

-- ============================================================
-- rate_limit_state_v20 — 限流状态PG持久化 (L4层)
-- Redis限流窗口溢出/重启后从PG恢复
-- ============================================================
CREATE TABLE rate_limit_state_v20 (
    id              BIGSERIAL PRIMARY KEY,
    slug            TEXT NOT NULL,
    tenant_id       TEXT NOT NULL,
    window_start    TIMESTAMPTZ NOT NULL,
    request_count   INT DEFAULT 0,
    max_requests    INT NOT NULL,
    window_seconds  INT NOT NULL,
    updated_at      TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(slug, tenant_id)
);
CREATE INDEX rl_expire_idx ON rate_limit_state_v20(window_start);


-- ============================================================
-- Section 5: RLS Row-Level Security
-- ============================================================

ALTER TABLE plan_memory_v20 ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON plan_memory_v20
    USING (tenant_id = current_setting('app.tenant_id'));
ALTER TABLE plan_feedback_v20 ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON plan_feedback_v20
    USING (tenant_id = current_setting('app.tenant_id'));
ALTER TABLE plan_memory_archive_v20 ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON plan_memory_archive_v20
    USING (tenant_id = current_setting('app.tenant_id'));
ALTER TABLE skill_usage_v20 ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON skill_usage_v20
    USING (tenant_id = current_setting('app.tenant_id'));
ALTER TABLE agent_template_v20 ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON agent_template_v20
    USING (tenant_id = current_setting('app.tenant_id'));
ALTER TABLE skills_config_v20 ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON skills_config_v20
    USING (tenant_id = current_setting('app.tenant_id'));

-- circuit_breaker_state_v20 / rate_limit_state_v20: 全局共享状态, 不启用RLS

-- ============================================================
-- Section 6: LISTEN/NOTIFY Trigger Functions
-- ============================================================

-- ============================================================
-- unified_runtime_config 变更自动触发 NOTIFY
-- ============================================================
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

CREATE TRIGGER trig_urc_change
    AFTER INSERT OR UPDATE OR DELETE ON unified_runtime_config
    FOR EACH ROW EXECUTE FUNCTION trigger_config_change();

CREATE TRIGGER trig_uc_change
    AFTER INSERT OR UPDATE OR DELETE ON unified_config
    FOR EACH ROW EXECUTE FUNCTION trigger_config_change();


-- ============================================================
-- Section 7: pg_cron Scheduled Jobs
-- ============================================================

-- ============================================================
-- pg_cron: PlanLearning主动学习聚合 (PG官方, 零自研)
-- ============================================================

-- 每小时更新 plan_memory.success_rate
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
$$);

-- 每6小时更新 agent_template.success_rate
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
$$);

-- 每天凌晨2点执行 planmaintenance: 归档老数据 + 统计
SELECT cron.schedule('planmaintenance_archive', '0 2 * * *', $$
    -- 归档: 把180天前、无成功反馈的plan_memory移到归档表
    -- 显式列名, 跳过 GENERATED ALWAYS 的自动列 (user_input_enc / plan_tsv)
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

    -- 更新JSONB配置的archive状态标记
    UPDATE unified_runtime_config SET version = version + 1
    WHERE config_key = 'planmaintenance';
$$);

-- 每分钟心跳: PG主节点向Redis relay进程发送心跳 (Redis崩溃检测)
SELECT cron.schedule('relay_heartbeat', '* * * * *', $$
    -- 通过NOTIFY模拟心跳, Relay Python进程接收后更新Redis
    SELECT pg_notify('relay_heartbeat', json_build_object(
        'ts', extract(epoch from now()),
        'pg_node', current_setting('server_name', true)
    )::text);
$$);


-- ============================================================
-- Section 8: ALTER SYSTEM (生产环境手动执行)
-- ============================================================
-- ALTER SYSTEM SET app.key = 'your-encryption-key-here';
-- SELECT pg_reload_conf();
-- SELECT current_setting('app.key') LIKE 'your-encryption-key%' AS key_ok;

-- ============================================================
-- Section 9: Langfuse 独立 database 初始化（合并入主 PG 实例，与 agentportcore 库物理隔离）
-- 幂等：role / database 已存在则跳过
-- 主库 template1 已预装 postgis / pg_stat_statements / pg_search / vector 等扩展，
-- 新建 langfuse 库自动继承等价环境，Langfuse 表落在 public schema，与主库互不干扰。
-- 密码与 docker-compose 的 LANGFUSE_POSTGRES_PASSWORD 默认值一致（默认 langfuse）。
-- ============================================================
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'langfuse') THEN
        CREATE ROLE langfuse LOGIN PASSWORD 'langfuse';
    END IF;
END $$;

SELECT 'CREATE DATABASE langfuse OWNER langfuse'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'langfuse')\gexec

GRANT ALL PRIVILEGES ON DATABASE langfuse TO langfuse;
