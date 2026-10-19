# AgentMesh

> 端到端开源多 Agent 产品骨架 —— 四层分层架构（Layer1 基础框架 / Layer2 编排框架 / Layer3 Agent 引擎 / Layer4 业务产品），六边形架构（端口-适配器模式），代码多对多、运行时一对多，零额外基础设施（PostgreSQL 同时承担 DB + 调度队列 + 事件流）。

## 架构

```
AgentMesh/
├── contracts/                # Layer1: 纯抽象 Protocol（EnginePort, StreamEvent, RunRequest...）
├── shared/                    # Layer1: 共享基础设施（DB 连接池、配置、日志、可观测性）
├── engines/
│   └── langgraph_pg/          # Layer3: 主引擎（LangGraph + Postgres Checkpoint）
│       ├── server/            # Control Plane: FastAPI 对外 API
│       ├── worker/            # Data Plane: Scheduler + CAS Lease + Run Executor + Reconciler
│       ├── domain/            # 纯逻辑 entities / ports / value_objects
│       ├── application/       # use_cases + deps 统一装配
│       └── infrastructure/   # 可插拔适配器（Postgres / PG LISTEN / 事件流 / LLM / Sandbox...）
├── apps/
│   └── product_a/             # Layer4: 示例业务产品（通过 contracts.EnginePort HTTP 调用 Layer3）
├── frontend/                  # 前端: Vue3 + TypeScript + Element Plus
├── scripts/                   # PostgreSQL 初始化脚本
├── docker-compose.yml         # 一键启动 Postgres + API + Worker + Product + Frontend
├── alembic.ini                # Alembic 迁移入口
├── pyproject.toml             # uv workspace 根配置
└── .env.example               # 统一 AGENTMESH_ 前缀环境变量
```

## 四层架构

| 层 | 目录 | 职责 | 技术栈 |
|---|---|---|---|
| Layer1 基础 | `contracts/`, `shared/` | 纯抽象 + 基础设施管道 | pydantic / SQLAlchemy / loguru / OpenTelemetry |
| Layer2 编排 | _(未来)_ | 跨引擎编排 / 多 Agent 协作 | LangGraph / AutoGen |
| Layer3 引擎 | `engines/langgraph_pg/` | Run 状态机 / CAS Lease / 调度 / 事件流 / 可插拔适配 | Python 3.14 + PostgreSQL |
| Layer4 产品 | `apps/product_a/` | 业务逻辑（Knowledge、RAG、权限等），通过 `contracts.EnginePort` 调用引擎 | FastAPI |

## 快速启动

```bash
# 1. 安装 uv
curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. 安装前端依赖
cd frontend && npm install && cd ..

# 3. 一键启动全部服务
docker compose up -d

# 4. 查看状态
docker compose ps
```

服务端口：

| 服务 | 端口 |
|---|---|
| PostgreSQL | 5432 |
| LangGraph PG API (Control Plane) | 8001 |
| LangGraph PG Worker (Data Plane) | 8002 |
| Product A (Layer4) | 8080 |
| 前端 Vue3 | 5173 |

## 开发约定（项目铁律）

1. **六边形架构**：domain 层禁止任何外部依赖；infrastructure 适配器必须实现 domain ports 接口。
2. **数据库 schema 物理隔离**：引擎表在 `engine_langgraph_pg`，产品表在 `product_a`；严禁跨 schema 直接读写。
3. **独立 Docker 镜像**：API / Worker / 每个 Layer4 各自独立 Dockerfile，禁止共用镜像。
4. **依赖倒置**：Layer4 只依赖 `contracts.EnginePort`，禁止 import Layer3 具体实现。
5. **零额外基础设施**：默认方案只用 PostgreSQL（LISTEN/NOTIFY 替代 Redis Stream，run_events 表替代事件总线）。
6. **契约测试**：所有新引擎实现必须通过 `contracts/` 定义的接口契约测试。

## 技术栈

| 域 | 选型 |
|---|---|
| 语言 | Python 3.14 (后端) / TypeScript 5.6 (前端) |
| 后端框架 | FastAPI |
| 前端框架 | Vue 3.5 + Vite 6 + Pinia 3 + Element Plus |
| 数据库 | PostgreSQL 16 + pgvector |
| ORM | SQLAlchemy 2.0 (async) |
| 迁移 | Alembic |
| 异步 | asyncpg / httpx / sse-starlette |
| 包管理 | uv workspace |
| 执行引擎 | LangGraph (Postgres Checkpoint) |
| 可观测性 | OpenTelemetry / Prometheus |