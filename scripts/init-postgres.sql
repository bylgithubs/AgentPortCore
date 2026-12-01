-- ============================================================
-- init-postgres.sql — ParadeDB 入口初始化脚本
--
-- 职责（与 docs/deployment.md §9.5 Schema 关键设计一致）：
--   1. 创建业务 schema (agentportcore)
--   2. 幂等创建扩展 (vector / pg_search / pg_trgm / pg_cron ...)
--      pg_jieba / zhparser 自动探测，镜像不带则跳过
--   3. 创建 Langfuse 独立 database（与主业务库物理隔离）
--   4. 注册 pg_cron 定时任务（alembic 主迁移不负责 cron）
--
-- 业务表 / 视图 / 函数 / 触发器 / RLS / 种子数据 全部由 Alembic 主迁移负责，
-- 本脚本不再建表，避免与 alembic 形成两套脱节的 schema 定义。
-- ============================================================

SET search_path TO agentportcore, public;

CREATE SCHEMA IF NOT EXISTS agentportcore;

-- ParadeDB 镜像预装 vector / pg_search / pg_stat_statements 等，IF NOT EXISTS 幂等安全
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_search;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- pg_cron: 必须配合 compose command 追加 `-c cron.database_name=$POSTGRES_DB`，
-- 且已通过 scripts/paradedb-bootstrap.sh 覆盖镜像内置 bootstrap，
-- 避免镜像在 postgres 库预建 pg_cron 导致 cron.database_name 不一致报错。
CREATE EXTENSION IF NOT EXISTS pg_cron;

-- 中文分词扩展：ParadeDB pg18 / 标准 PG18 均不带，探测到才创建，否则自动跳过
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'pg_jieba') THEN
        CREATE EXTENSION IF NOT EXISTS pg_jieba;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'zhparser') THEN
        CREATE EXTENSION IF NOT EXISTS zhparser;
    END IF;
END $$;

-- ============================================================
-- Langfuse 独立 database 初始化（合并入主 PG 实例，与 agentportcore 库物理隔离）
-- 幂等：role / database 已存在则跳过。
-- 主库 template1 已预装 vector / pg_search 等扩展，新建 langfuse 库自动继承，
-- Langfuse 表落在 public schema，与主业务库互不干扰。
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

-- ============================================================
-- pg_cron 定时任务注册（唯一注册点：alembic 主迁移与运行时代码均不注册 cron）
-- 引用的业务表由 alembic 在 postgres healthy 后创建；
-- cron.schedule 仅存储 job 定义，不校验引用对象，执行时表已就绪。
-- ============================================================

-- 每小时更新 plan_memory.success_rate / feedback_count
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

-- 每6小时更新 agent_template.success_rate / usage_count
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

-- 每天凌晨2点归档老数据 + 统计标记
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
$$);

-- 每分钟心跳：PG 主节点向 Redis relay 进程发送心跳（Redis 崩溃检测）
SELECT cron.schedule('relay_heartbeat', '* * * * *', $$
    SELECT pg_notify('relay_heartbeat', json_build_object(
        'ts', extract(epoch from now()),
        'pg_node', current_setting('server_name', true)
    )::text);
$$);