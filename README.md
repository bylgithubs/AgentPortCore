# AgentHexCore

> 分布式多 Agent 编排平台 — **方案2：三层六边形架构 + 核心域动态分裂**。
> Layer1 Adapter（接口/协议/基础设施）→ Layer2 Application Facade（编排用例）→ Layer3 Domain Core（稳定域 + 动态域 双核心）。
> LangGraph 1.2 StateGraph 驱动动态域 Wave 级并行执行，PostgreSQL 单库承担持久化 + CAS Lease + LISTEN/NOTIFY。

## 三层六边形架构

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ Layer 1 — Adapter (接口/协议/基础设施)                                        │
│                                                                              │
│  interfaces/cli  server/routers  mcp_server  a2a  dev-gateway                │
│  infrastructure/postgres  event_bus  llm_gateway  knowledge  federation       │
│  contracts/*.py (EnginePort / DagSessionPort / ...)                          │
│  shared/* (config / database / observability)                                │
│                                                                              │
│  ⚠️ 硬边界① Adapter 禁止 import domain.services（只允许 import domain.ports） │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │ CoreFacadePort / DynamicPortBundle (构造注入)
┌──────────────────────────────────▼───────────────────────────────────────────┐
│ Layer 2 — Application Facade (编排用例)                                      │
│                                                                              │
│  application/use_cases/run_executor  agent_stream  dag_orchestrator          │
│  application/services/dag_orchestrator                                       │
│                                                                              │
│  ⚠️ 硬边界② 禁止 import 任何 infrastructure 内部实现，只能走 Core Port 协议   │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │
┌──────────────────────────────────▼───────────────────────────────────────────┐
│ Layer 3 — Domain Core (双核心域)                                             │
│                                                                              │
│ ┌─ stable/ ────────────────────────────────────────────────────────────────┐ │
│ │ 稳定核心域 — 季度/年度级变化，唯一对外 Port 组 CoreFacadePort              │ │
│ │                                                                           │ │
│ │   PermissionPort (权限)  QuotaPort (配额)  ConsistencyPort (一致性)        │ │
│ │   DataModelPort (CRUD)   EngineServicePort (引擎路由)                     │ │
│ │                                                                           │ │
│ │   services/core_facade_impl.py  ← 唯一稳定域对外入口                       │ │
│ │                                                                           │ │
│ │  ⚠️ 硬边界③ stable 禁止 import dynamic（禁止反向依赖）                    │ │
│ └───────────────────────────────────────────────────────────────────────────┘ │
│                                                                              │
│ ┌─ dynamic/ ────────────────────────────────────────────────────────────────┐ │
│ │ 动态核心域 — 周/日/运行时级变化，4 组 Port 聚合 DynamicPortBundle          │ │
│ │                                                                           │ │
│ │   PlanningPort       ← LangGraph 1.2 StateGraph Wave 级并行                │ │
│ │   CollaborationPort  ← BoundedCollaboration 加权共识 + FederationRouter   │ │
│ │   SemanticPort       ← ComplexityEstimator + intent 分类 + agent 匹配      │ │
│ │   InterventionPort   ← eval_engine L1/L2 + HumanReviewQueue L3 人工评审    │ │
│ │                                                                           │ │
│ │   services/port_group_impl.py  ← 默认绑定实现，高频变化集中于此            │ │
│ │   ports/port_groups.py         ← Port Protocol 定义                       │ │
│ └───────────────────────────────────────────────────────────────────────────┘ │
│                                                                              │
│  entities/   ports/   services/   value_objects/   mocks/                    │
└──────────────────────────────────────────────────────────────────────────────┘
```

## 三条硬边界（架构铁律）

| 边界 | 规则 | 静态检查 |
|------|------|----------|
| ① Adapter ↔ Core | `interfaces/` 和 `infrastructure/` 禁止 import `domain.services`（允许 import `domain.ports` Protocol） | `architecture_boundary_checker.py` |
| ② Application ↔ Domain | `application/` 禁止 import `infrastructure/` 任何内部实现 | 同上 |
| ③ Core 稳定域 ↔ 动态域 | `stable/` 禁止 import `dynamic/`；动态域只能通过 `CoreFacade` Port 访问稳定域 | 同上 |

**集成位置**：CI/CD GitHub Actions（必过关卡）+ pre-commit hook（本地提交拦截）

## 目录结构

```
AgentHexCore/
├── contracts/                  # Layer1 协议层: 纯 Protocol 定义
│   ├── engine.py              #   EnginePort (create_run / stream_run / cancel / resume)
│   ├── dag_session.py          #   DagSessionPort (DAG 并行会话管理)
│   ├── token_governor.py       #   TokenGovernorPort (三类 Token 预算治理)
│   ├── collaboration.py        #   CollaborationPort (加权共识协作)
│   ├── reconciler.py           #   ReconcilerPort (统一恢复)
│   └── run.py / event.py / agent.py / exceptions.py
├── shared/                     # Layer1 共享基础设施
│   ├── config/                #   pydantic-settings 统一配置
│   ├── database/              #   asyncpg 连接池 + schema 常量
│   ├── engine_registry.py     #   entry_points 自动发现注册
│   └── observability/         #   OTel / Prometheus 管道
├── engine/                     # Layer2 + Layer3 (执行引擎 + 领域内核)
│   └── src/agenthexcore/engine/
│       ├── domain/            # Layer3 Domain Core (双核心域)
│       │   ├── stable/        #   稳定核心域 — Port Protocol + CoreFacade
│       │   │   ├── ports/core_facade.py
│       │   │   └── services/core_facade_impl.py
│       │   ├── dynamic/       #   动态核心域 — LangGraph + eval_engine
│       │   │   ├── ports/port_groups.py
│       │   │   └── services/port_group_impl.py
│       │   ├── entities/      #   DagPlan / DagSession / Run / ContentBlock / AgentManifest
│       │   ├── ports/         #   跨域 Port 协议
│       │   ├── services/      #   共享 Domain Services (DagPlanBuilder / Governance / EvalEngine / ...)
│       │   ├── value_objects/ #   ComplexityLevel / TokenBudget / ...
│       │   └── mocks/         #   Mock Port 实现 (单元测试隔离)
│       ├── application/       # Layer2 Application Facade
│       │   ├── services/dag_orchestrator.py
│       │   └── use_cases/run_executor.py / agent_stream.py / ...
│       ├── infrastructure/    # Layer1 Adapter 实现
│       │   ├── postgres/      #   CAS Lease / RunRepository / SQLAlchemy / Alembic
│       │   ├── event_bus/     #   PG LISTEN/NOTIFY 事件流
│       │   ├── langgraph/     #   LangGraph runtime
│       │   ├── knowledge/     #   RAG 全管道
│       │   ├── llm_gateway/   #   多 Provider LLM 网关
│       │   └── federation/    #   跨节点联邦
│       ├── interfaces/        # Layer1 Adapter 接口
│       ├── server/            #   FastAPI Control Plane
│       ├── worker/            #   Data Plane Worker
│       └── architecture_boundary_checker.py  # 架构铁律静态检查器
├── apps/                       # Layer4 业务产品（只依赖 contracts.EnginePort）
│   └── product_a/
├── alembic.ini
├── docker-compose.yml
├── pyproject.toml             # uv workspace (contracts / shared / engine / apps / mcp_ecosystem)
├── .pre-commit-config.yaml    # 含 architecture-boundary-check + pytest
└── .github/workflows/ci.yml   # 含 architecture-boundary-check 必过关卡
```

## LangGraph 1.2 Wave 级并行

动态域 PlanningPort 用 DagPlan.waves 构建真正的 Wave 并行 StateGraph：

```python
# DagPlanBuilder 输出
plan.waves = [['node_0'], ['node_1', 'node_2', 'node_3'], ['verify']]

# LangGraph StateGraph 自动构建：
# node_0 → node_1, node_2, node_3（并行）
# node_1 + node_2 + node_3 → verify（汇合）
# verify → END

exec_result = await bundle.planning.execute_plan(plan, context)
# 返回: {
#   "plan_type": "langgraph_wave_parallel",
#   "waves_count": 3,
#   "waves": [['node_0'], ['node_1','node_2','node_3'], ['verify']],
#   "state": { "step_results": {...}, "execution_trace": [...] },
# }
```

## 核心机制

| 机制 | 实现 |
|------|------|
| CAS Lease | PostgreSQL `UPDATE run SET status='running' WHERE id=? AND status='queued'` |
| LangGraph Wave | `StateGraph` + `Annotated[dict, reducer]` 处理并行写冲突 |
| BoundedCollaboration | 8 态状态机 + role_weights + 0.6 共识阈值 |
| 三层评估 | L1 规则匹配 → L2 LLM Judge → L3 HumanReviewQueue 人工评审 |
| TokenGovernor | LLM / Knowledge / MCP 三类 Token 统一预算治理 |
| UnifiedReconciler | Lease 过期 + Checkpoint 中断 + Ingest 卡壳 三类场景统一恢复 |
| 架构铁律 | `architecture_boundary_checker.py` 静态扫描 + CI/CD + pre-commit 三重守护 |

## 快速启动

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
uv sync --all-extras
cd frontend && pnpm install && cd ..
docker compose up -d

# 架构铁律检查
uv run python -m agenthexcore.engine.architecture_boundary_checker .
# → BOUNDARY CHECK: PASSED (0 violations)

# 全量测试
uv run pytest tests/ -q
# → 516 passed, 64 skipped, 0 failed
```

## 开发约定

1. **构造注入**：禁止 Service Locator 反模式，Port 依赖通过 `CoreFacade` / `DynamicPortBundle` 单例工厂构造注入
2. **Schema 物理隔离**：引擎表 `agenthexcore`，产品表 `product_a`
3. **API 与 Worker 分离**：Control Plane (FastAPI) + Data Plane (Worker) 进程分离，PG 协调
4. **契约先行**：新 Port 实现必须通过 `tests/contracts/test_core_port_protocol.py` 双向契约测试
5. **Mock 优先**：单元测试用 `domain.mocks` Fake Port 隔离，不依赖 LangGraph / eval_engine
6. **架构铁律**：任何 `architecture_boundary_checker` 失败都是**构建阻塞级**错误

## 技术栈

| 域 | 选型 |
|---|---|
| 语言 | Python 3.13+ / TypeScript 5.x |
| 后端框架 | FastAPI + **LangGraph 1.2+** + LangChain 0.4+ |
| 前端框架 | Vue 3.x + Vite + pnpm workspace |
| 数据库 | PostgreSQL 16 + pgvector |
| ORM | SQLAlchemy 2.0 async |
| 包管理 | uv workspace (后端) / pnpm workspace (前端) |
| 可观测性 | OpenTelemetry / Prometheus |
| 协议 | MCP / A2A |
| 质量 | pytest 9 / pytest-asyncio / ruff / basedpyright |