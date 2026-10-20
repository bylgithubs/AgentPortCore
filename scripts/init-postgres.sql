-- PostgreSQL 初始化脚本 — pgvector + pg_bm25 + pg_trgm 原生向量/语义/模糊搜索扩展
-- 需要在 db 容器首次启动时以 superuser 执行

-- 必须是前 3 行
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS bm25;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE SCHEMA IF NOT EXISTS agenthexcore;
CREATE SCHEMA IF NOT EXISTS product_a;

GRANT ALL ON SCHEMA agenthexcore TO agenthexcore;
GRANT ALL ON SCHEMA product_a TO agenthexcore;
GRANT ALL ON DATABASE agenthexcore TO agenthexcore;

ALTER DATABASE agenthexcore SET search_path TO agenthexcore, public;

-- === 向量/语义检索索引示例（供 knowledge pipeline 参考） ===
-- CREATE TABLE agenthexcore.embeddings (
--     id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
--     content TEXT NOT NULL,
--     embedding vector(1024),
--     metadata JSONB DEFAULT '{}',
--     created_at TIMESTAMPTZ DEFAULT NOW()
-- );
-- CREATE INDEX ON agenthexcore.embeddings USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);

-- === BM25 全文检索索引示例 ===
-- CREATE INDEX ON agenthexcore.documents USING bm25 (id, content) WITH (key_field='id');

-- === pg_trgm 模糊匹配索引示例 ===
-- CREATE INDEX ON agenthexcore.documents USING gin (content gin_trgm_ops);
