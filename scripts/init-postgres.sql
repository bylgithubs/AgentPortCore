-- PostgreSQL 初始化脚本 — ParadeDB pg18 / 标准 Postgres 18
-- 幂等安全: CREATE EXTENSION IF NOT EXISTS + DO block 探测缺失扩展自动跳过
-- ParadeDB pg18 自带: vector, pg_search, pg_trgm
-- 标准 Postgres 18 需额外安装: vector (pgvector 扩展包), pg_trgm (contrib)

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_search;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- 中文分词扩展: pg_jieba / zhparser 不属于标准 PG / ParadeDB
-- 如果镜像没预装这些扩展, 自动跳过 (不报错, 不阻断启动)
DO $$
DECLARE
    _ext TEXT;
BEGIN
    FOREACH _ext IN ARRAY ARRAY['pg_jieba', 'zhparser'] LOOP
        IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = _ext) THEN
            EXECUTE format('CREATE EXTENSION IF NOT EXISTS %I', _ext);
        ELSE
            RAISE NOTICE 'Extension % not available on this image — skipping', _ext;
        END IF;
    END LOOP;
END $$;

CREATE SCHEMA IF NOT EXISTS agentportcore;
CREATE SCHEMA IF NOT EXISTS product_a;

GRANT ALL ON SCHEMA agentportcore TO agentportcore;
GRANT ALL ON SCHEMA product_a TO agentportcore;
GRANT ALL ON DATABASE agentportcore TO agentportcore;

ALTER DATABASE agentportcore SET search_path TO agentportcore, public;
