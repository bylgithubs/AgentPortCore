# AgentHexCore

> 分布式多 Agent 编排平台 — 四层架构（contracts/shared → engine → orchestrator → apps），六边形领域内核（domain/ports + services + application/use_cases + infrastructure），PostgreSQL 单库同时承担持久化 + CAS Lease 原子抢占 + LISTEN/NOTIFY 事件流，零额外基础设施依赖。

## 架构

```
AgentHexCore/
├── contracts/                     # 协议层: 纯 Protocol 定义
│   ├── engine.py                  #   EnginePort (create_run / stream_run / cancel / resume ...)
│   ├── dag_session.py              #   DagSessionPort (DAG 并行会话管理)
│   ├── token_governor.py           #   TokenGovernorPort (三类 Token 预算治理)
│   ├── collaboration.py            #   CollaborationPort (加权共识协作)
│   ├── reconciler.py               #   ReconcilerPort (统一恢复)
│   ├── run.py / event.py / agent.py / exceptions.py
├── shared/                         # 共享基础设施
│   ├── config/                    #   pydantic-settings 统一配置
│   ├── database/                  #   asyncpg 连接池 + schema 常量
│   ├── engine_registry.py         #   entry_points 自动发现注册
│   └── observability/             #   OTel / Prometheus 管道
├── engine/                         # 执行引擎 (六边形架构)
│   ├── src/agenthexcore/engine/
│   │   ├── domain/
│   │   │   ├── entities/          #   DagPlan / DagSession / Run / ContentBlock / AgentManifest ...
│   │   │   ├── ports/             #   LeaseManagerPort / RunRepositoryPort / EventBusPort / KnowledgeBasePort ...
│   │   │   ├── services/          #   DagPlanBuilder / BoundedCollaboration / UnifiedReconciler / TokenGovernor
│   │   │   └── value_objects/
│   │   ├── application/
│   │   │   └── use_cases/         #   Run orchestration flows
│   │   ├── infrastructure/
│   │   │   ├── postgres/          #   CAS Lease / RunRepository / SQLAlchemy models / Alembic
│   │   │   ├── event_bus/         #   PG LISTEN/NOTIFY 事件流
│   │   │   ├── checkpoint/        #   LangGraph Postgres Checkpoint
│   │   │   ├── langgraph/         #   LangGraph runtime
│   │   │   ├── knowledge/         #   RAG 全管道 (DocParser/Chunker/Embeddings/VectorStore/RRF)
│   │   │   ├── llm_gateway/       #   多 Provider LLM 网关
│   │   │   ├── object_store/      #   S3/GCS/本地对象存储
│   │   │   ├── sandbox/           #   安全沙箱
│   │   │   ├── federation/        #   跨节点联邦
│   │   │   └── observability/     #   OTel / Prometheus
│   │   ├── server/                #   Control Plane (FastAPI lifespan + routers + middleware)
│   │   ├── worker/                #   Data Plane (CAS Lease 抢占 + PG 事件消费)
│   │   └── config/                #   Settings
│   └── pyproject.toml
├── orchestrator/                   # 编排层
│   ├── src/agenthexcore/orchestrator/
│   │   ├── dag_executor.py        #   Wave 并行分组执行
│   │   ├── collaboration_engine.py #   BoundedCollaboration 加权共识
│   │   ├── replanner.py           #   失败自动重规划
│   │   └── federation_router.py   #   跨节点任务路由
│   └── pyproject.toml
├── apps/                           # 业务产品
│   └── product_a/
├── alembic.ini                     # 迁移入口
├── docker-compose.yml              # 一键启动
├── pyproject.toml                  # uv workspace
└── .env.example
```

## 四层架构

| 层 | 目录 | 职责 |
|---|---|---|
| Layer1 协议 | `contracts/` `shared/` | 纯 Protocol + 共享基础管道 |
| Layer2 执行内核 | `engine/` | CAS Lease 原子抢占 / Run 状态机 / PG 事件流 / LangGraph / Knowledge / MCP |
| Layer3 编排 | `orchestrator/` | DAG Wave 并行 / 加权共识协作 / 自动重规划 / 联邦路由 |
| Layer4 产品 | `apps/` | 业务域（Knowledge、RAG、权限），只依赖 `contracts.EnginePort` |

## 核心机制

- **CAS Lease**：PostgreSQL `UPDATE run SET status='running', lease_expires_at=... WHERE id=? AND status='queued'`，受影响行=1 即抢占成功
- **PG LISTEN/NOTIFY**：持久化事件流，跨节点广播 Run/DAG/Ingest 事件
- **Kahn 拓扑排序**：纯 Python 零依赖，构建 DAG + Wave 并行分组
- **BoundedCollaboration**：8 态严格状态机 + role_weights 角色权重 + 0.6 共识阈值
- **TokenGovernor**：统一治理 LLM / Knowledge / MCP 三类 Token，预算限制联动熔断
- **UnifiedReconciler**：扫描 CAS Lease 过期 + Checkpoint 中断 + Ingest 队列卡壳三类场景

## 快速启动

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
cd frontend && npm install && cd ..
docker compose up -d
docker compose ps
```

## 开发约定

1. **六边形架构**：domain 层零外部依赖；infrastructure 适配器必须实现 domain ports 接口
2. **Schema 物理隔离**：引擎表在 `agenthexcore`，产品表在 `product_a`
3. **独立进程**：API（Control Plane）与 Worker（Data Plane）进程分离，通过 PostgreSQL 协调
4. **依赖倒置**：Layer4 只依赖 `contracts.EnginePort`，禁止 import 引擎具体实现
5. **零额外基础设施**：Redis / Kafka 均为可选，默认只用 PostgreSQL
6. **契约测试**：新引擎实现必须通过 `contracts/` 定义的接口契约

## 技术栈

| 域 | 选型 |
|---|---|
| 语言 | Python 3.13+ / TypeScript |
| 后端 | FastAPI + LangGraph |
| 数据库 | PostgreSQL 16 + pgvector |
| ORM | SQLAlchemy 2.0 async |
| 迁移 | Alembic |
| 异步 | asyncpg / httpx / sse-starlette |
| 包管理 | uv workspace |
| 可观测性 | OpenTelemetry / Prometheus |
| 协议 | MCP / A2A |