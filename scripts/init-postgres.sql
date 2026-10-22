-- PostgreSQL 初始化脚本 — ParadeDB pg18
-- ParadeDB 自带 pgvector + pg_search（统一 bm25/向量/全文混合） + pg_trgm
-- CREATE EXTENSION IF NOT EXISTS 是幂等安全的

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_search;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- 中文分词（二选一即可，都装也可以自动探测择优）
CREATE EXTENSION IF NOT EXISTS pg_jieba;
CREATE EXTENSION IF NOT EXISTS zhparser;

CREATE SCHEMA IF NOT EXISTS agenthexcore;
CREATE SCHEMA IF NOT EXISTS product_a;

GRANT ALL ON SCHEMA agenthexcore TO agenthexcore;
GRANT ALL ON SCHEMA product_a TO agenthexcore;
GRANT ALL ON DATABASE agenthexcore TO agenthexcore;

ALTER DATABASE agenthexcore SET search_path TO agenthexcore, public;

-- === 向量检索索引示例（pgvector 协议完全兼容 ParadeDB） ===
-- CREATE TABLE agenthexcore.embeddings (
--     id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
--     content TEXT NOT NULL,
--     embedding vector(1024),
--     metadata JSONB DEFAULT '{}',
--     created_at TIMESTAMPTZ DEFAULT NOW()
-- );
-- CREATE INDEX ON agenthexcore.embeddings USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);

-- === pg_search 全文/混合检索索引示例 ===
-- CREATE INDEX ON agenthexcore.documents USING bm25 (id, content) WITH (key_field='id');

-- === pg_trgm 模糊匹配索引示例 ===
-- CREATE INDEX ON agenthexcore.documents USING gin (content gin_trgm_ops);