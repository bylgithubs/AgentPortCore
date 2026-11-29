# 知识库 / RAG — ParadeDB 多策略检索管道

> AgentPortCore 的知识库以 **ParadeDB pg18** 为统一底座（`pgvector` 向量 + `pg_search` BM25 全文），围绕「摄取 → 索引 → 检索 → 评估 → 维护」构建完整 RAG 管道，支持 vector / BM25 / hybrid / hybrid_rerank / graph 多种检索策略，以及多模态解析、CRAG / 上下文压缩 / 时序权威重排等质量增强。知识库读取统一受权限系统（`kb:read`）约束。

## 文档位置

- 本文件：`docs/KNOWLEDGE.md` — 知识库 / RAG 完整技术文档
- 顶层导航：[README.md](../README.md) · [ARCHITECTURE.md](./ARCHITECTURE.md) · [MEMORY.md](./MEMORY.md)（检索共享同一向量底座）

---

## 1. 总体架构

```
┌──────────────────────────────────────────────────────────────────────────┐
│                         摄取侧（Ingestion）                               │
│  sources（url/connector/mindmap）→ file_service → FileIngestor            │
│    parsers（pdf/docx/excel/csv/json/html/plain/image/audio/video）        │
│      → chunking（recursive/parent_child/semantic/ragflow/separator）       │
│        → dedup（content_hash 去重）→ embedding（默认文本嵌入模型）          │
│          → 写入 chunks + 向量索引 + content_hash 版本                       │
│          → 可选 graph 抽取（LLM 抽取实体关系 → neo4j / pg）                 │
│  异步化：ingest_queue（PG 队列 + 定时清理 janitor）                        │
└──────────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                      存储底座（ParadeDB pg18）                            │
│   PG chunks 表（content + metadata + content_hash 版本）                   │
│   ├── pgvector  向量索引（默认后端，可换 Milvus / Qdrant）                  │
│   ├── pg_search BM25 索引（paradedb.score 评分；降级 tsvector GIN + trgm） │
│   └── graph  知识图谱（neo4j_repository / pg_repository）                  │
└──────────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                       检索侧（Retrieval）                                  │
│  RetrievalEngine.search(strategy, query, kb_ids, filters)                 │
│    ┌────────────────────────────────────────────────────────────┐         │
│    │ 按阶段熔断 (circuit_breaker)：dense / sparse / graph / trgm │         │
│    └────────────────────────────────────────────────────────────┘         │
│    dense  (vector)    sparse (BM25)    graph (图谱)    trgm (模糊)          │
│        └────────── RRF 融合 (rrf_k=60) ──────────┘                         │
│    → query_expansion / query_router / contextual_rag / crag               │
│    → context_compaction 上下文压缩                                         │
│    → temporal_authority_rerank 时序/权威重排                              │
│    → SearchResult（带 provenance 溯源、graph_score、rerank 分）            │
└──────────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
                  Agent 上下文 / RAG 回答（由编排层消费）
                  横切：cache 缓存 · metrics Prometheus · evaluations 评测
```

---

## 2. 摄取管道（Ingestion）

### 2.1 解析器（parsers/）

`ParserRegistry` 按扩展名/内容类型分发，覆盖：

| 类别 | 解析器 |
|------|--------|
| 文档 | `pdf.py`、`docx.py`、`excel_parser.py`、`csv_parser.py`、`json_parser.py`、`html_parser.py`、`plain.py` |
| 多模态 | `image_parser.py`（视觉/OCR + 缩略图）、`audio_parser.py`（ASR）、`video_parser.py`（抽帧 + 语音） |
| 脑图 | `sources/mindmap.py` |

`FileIngestor._detect_content_type`（`ingest.py`）维护扩展名 → 内容类型映射（image/audio/video/document/text），统一调度。token 数用 `tiktoken` 按默认嵌入模型估算，失败降级 `len//4`。

### 2.2 分块器（chunking/）

`get_chunker(strategy)` 工厂（`chunking/registry.py`），可选策略：

- `recursive` — 递归字符分块（默认通用）
- `parent_child` — 父子分块（检索小块、返回大块上下文）
- `semantic` — 语义分块（嵌入相似度断点）
- `ragflow_semantic` — RAGFlow 风格语义分块
- `separator` — 分隔符分块

### 2.3 去重、嵌入与版本

- **去重**：`dedup.py` 基于 `content_hash`（内容哈希）判断重复块，避免重复嵌入与索引膨胀
- **嵌入**：默认嵌入模型由 `knowledge_default_embedding_model` 配置；`_estimate_tokens` 估算 token 成本
- **版本管理**：`content_hash` 作为内容版本指纹，文件重摄取时识别增量（未变更块跳过重嵌入）
- **定时清理**：`janitor.py` 清理过期摄取记录；`maintenance.py` / `reindex.py` 支持重建索引

### 2.4 异步摄取队列

`ingest_queue.py`：大文件摄取走 PG 队列异步执行（与 Run 调度同构的队列模式），避免阻塞 API；摄取进度通过事件总线广播。

### 2.5 图谱抽取（Graph RAG）

`graph/extractor_llm.py` 用 LLM 从文本抽取实体与关系，写入 `graph/neo4j_repository.py`（Neo4j）或 `graph/pg_repository.py`（PG 图存储），由 `graph/service.py` 协调。

---

## 3. 检索管道（Retrieval）

### 3.1 检索策略

`RetrievalEngine`（`retrieval/engine.py`）按 `strategy` 调度，底层可组合：

| 策略 | 实现 | 说明 |
|------|------|------|
| `vector`（dense） | `dense_retriever.multi_backend_dense_retrieve` | 向量余弦检索，多后端 |
| `bm25`（sparse） | `sparse_retriever.sparse_retrieve` | BM25 全文检索（ParadeDB pg_search） |
| `hybrid` | RRF 融合 dense + sparse | `rrf_fuse(rrf_k=60)` 倒数秩融合 |
| `hybrid_rerank` | hybrid + 重排模型 | 融合后再经重排 |
| `graph` | `graph/retriever.py::graph_retrieve` | 知识图谱检索（实体/关系路径） |

增强组件：

- **query_expansion** — 查询扩展（多查询召回）
- **query_router** — 路由（按查询特征选择策略/知识库）
- **contextual_rag** — 上下文 RAG（为每个 chunk 生成上下文摘要再索引/检索）
- **crag** — 正确 RAG（检索质量评估 + 知识求精/重写，`retrieval/crag.py`）
- **context_compaction** — 上下文压缩，控制进 LLM 的 token 量
- **temporal_authority_rerank** — 时序新鲜度 + 来源权威度重排（`kb_temporal_rerank_enabled` / `kb_authority_rerank_enabled`）

### 3.2 BM25 实现（ParadeDB pg_search）

`sparse_retriever.py` 启动时探测 PG 扩展能力（`pg_search` / `pg_bm25` / `pg_jieba` / `zhparser`）：

- 若 `pg_search` 可用且 chunks 表存在 BM25 索引 → 用 `paradedb.score(c.content)` 评分（`_query_pg_search_bm25`）
- 否则降级 `tsvector GIN` + `ts_rank_cd`（`_query_tsvector_bm25`，按 `zhparser`/`simple` 选择中文分词配置）
- 再降级 `pg_trgm` 模糊匹配（`trgm_retriever`）

中文分词：优先 `zhparser`，回退 `simple`。

### 3.3 多后端向量存储（vector/）

`vector/factory.py` 工厂，默认 `pgvector`，可配置切换：

| 后端 | 文件 | 适用 |
|------|------|------|
| **pgvector**（默认） | `pgvector_store.py` | ParadeDB 单库零额外依赖 |
| Milvus | `milvus_store.py` | 大规模向量专用 |
| Qdrant | `qdrant_store.py` | 高性能向量专用 |

`multi_backend_dense_retrieve` 支持多后端并行召回后合并，适配混合部署。

### 3.4 按阶段熔断

`retrieval/circuit_breaker.py`：dense / sparse / graph / trgm 四个召回阶段各自独立熔断（`knowledge_circuit_breaker_enabled`），某一后端持续故障时自动降级跳过，避免拖垮整体检索；熔断状态上报 Prometheus（`knowledge_circuit_state` gauge）。可选用 Redis 跨节点同步熔断状态（`knowledge_cb_redis_sync`）。

### 3.5 结果与溯源

`SearchResult`（`domain/ports/knowledge_base.py`）携带 `provenance`（文件/块来源）、`graph_score`、重排分等。`crag_strategy` 等元信息写入 provenance payload，便于调试与评估。

---

## 4. 评测（evaluations/）

知识库检索质量可量化评测：

| 文件 | 评测方式 |
|------|---------|
| `deterministic.py` | 确定性指标（召回率、命中率、MRR 等，无 LLM 依赖） |
| `llm_judge.py` | LLM 评判（相关性打分） |
| `benchmark.py` | 基准套件汇总 |
| `service.py` | 评测服务编排 |

---

## 5. 权限与多租户隔离

知识库不是孤立功能，与权限系统深度集成：

- **访问控制**：检索前经 `PermissionPort.authorize("kb", kb_id, ..., "read")` 校验，无 `kb:read` 权限的知识库不参与召回
- **继承权限**：SpiceDB Schema 中 `knowledge_base` 继承 `project->read`，并支持 `agent` 关系直通（Agent 可访问其绑定的知识库）
- **行级隔离**：chunks 等表通过租户维度隔离；配置表走 `unified_config` 的 RLS 策略
- 详见 [PERMISSION.md](./PERMISSION.md) §3

---

## 6. 关键配置（config/settings.py）

| 配置 | 说明 |
|------|------|
| `knowledge_default_embedding_model` | 默认嵌入模型（影响 tiktoken 估算与嵌入调用） |
| `knowledge_sparse_retriever_enabled` | 启用 BM25 稀疏检索 |
| `knowledge_graph_retriever_enabled` | 启用图谱检索 |
| `knowledge_circuit_breaker_enabled` | 启用按阶段熔断 |
| `knowledge_cb_failure_threshold` / `recovery_seconds` | 熔断阈值与恢复时间 |
| `knowledge_cb_redis_sync` | 跨节点 Redis 同步熔断 |
| `kb_temporal_rerank_enabled` / `kb_authority_rerank_enabled` | 时序/权威重排 |
| 向量后端相关 | `vector/factory.py` 选择 pgvector / milvus / qdrant |

---

## 7. 架构树形图

```
知识库 / RAG
│
├── 摄取管道（Ingestion）
│   ├── sources/  数据源
│   │   ├── base.py · registry.py
│   │   ├── url_source.py      URL 抓取
│   │   ├── connectors.py      外部连接器
│   │   └── mindmap.py         脑图
│   ├── ingest.py  FileIngestor（扩展名→内容类型分发 + token 估算）
│   ├── ingest_queue.py        异步摄取队列
│   ├── parsers/  解析器（ParserRegistry）
│   │   ├── pdf · docx · excel · csv · json · html · plain
│   │   └── image（视觉/OCR）· audio（ASR）· video（抽帧+语音）
│   ├── chunking/  分块器（registry 工厂）
│   │   └── recursive · parent_child · semantic · ragflow_semantic · separator
│   ├── dedup.py                content_hash 去重
│   ├── compression.py          内容压缩
│   └── graph/extractor_llm.py  LLM 图谱抽取
│
├── 存储底座
│   ├── ParadeDB pg18（统一）
│   │   ├── pgvector  向量索引（默认后端）
│   │   ├── pg_search BM25 索引（paradedb.score）
│   │   └── tsvector GIN + pg_trgm  降级路径
│   ├── vector/  多后端向量工厂（factory.py）
│   │   ├── pgvector_store.py  [默认]
│   │   ├── milvus_store.py
│   │   └── qdrant_store.py
│   └── graph/  图谱存储
│       ├── neo4j_repository.py
│       └── pg_repository.py
│
├── 检索管道（Retrieval）retrieval/
│   ├── engine.py  RetrievalEngine（策略调度 + 熔断编排）
│   ├── dense_retriever.py    multi_backend_dense_retrieve（向量）
│   ├── sparse_retriever.py   BM25（pg_search → tsvector 降级）
│   ├── trgm_retriever.py     pg_trgm 模糊
│   ├── graph/retriever.py    图谱检索
│   ├── rrf_fusion.py         RRF 倒数秩融合（rrf_k=60）
│   ├── circuit_breaker.py    按阶段熔断（dense/sparse/graph/trgm）
│   ├── query_expansion.py    查询扩展
│   ├── query_router.py       策略/知识库路由
│   ├── contextual_rag.py     上下文 RAG
│   ├── crag.py               Corrective RAG
│   └── context_compaction.py 上下文压缩
│   ── 重排：temporal_authority_rerank（时序 + 权威）
│
├── 服务层 services/
│   ├── kb_service.py     知识库 CRUD / 配置
│   ├── chunk_service.py  块管理
│   └── file_service.py   文件管理
│
├── 评测 evaluations/
│   ├── deterministic.py  无 LLM 指标（召回/MRR）
│   ├── llm_judge.py      LLM 相关性评判
│   ├── benchmark.py      基准套件
│   └── service.py
│
├── 维护
│   ├── janitor.py        过期摄取清理
│   ├── maintenance.py    索引维护
│   └── reindex.py        重建索引
│
└── 横切
    ├── cache.py          检索结果缓存（metrics: cache_hit_ratio）
    ├── metrics.py        Prometheus 指标
    └── prompt_templates.py  RAG prompt 模板
```