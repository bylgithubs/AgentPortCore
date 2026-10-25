# AgentPortCore

> 分布式多 Agent 编排平台 — **方案2：三层六边形架构（三核心角色簇） + 核心域动态分裂**。
> 分层约定：Layer 1 Domain Core（最内，业务规则）→ Layer 2 Application Facade（中间，编排用例）→ Layer 3 Adapter（外围，技术实现）→ Layer 4 消费层（最外，可选）。
> LangGraph 1.2 StateGraph 驱动动态域 Wave 级并行执行，PostgreSQL 单库承担持久化 + CAS Lease + LISTEN/NOTIFY。

### 分层约定说明

本项目采用**从外到内边界对齐编号**：Layer 数字越大越靠外层，越小越靠近业务规则核心，且**1:1 对齐架构铁律的违规检测范围**。六边形架构的"三层"指三个核心角色簇（Adapter / Application / Domain Core），与 Layer 编号无数量等价关系。

| Layer | 角色 | 稳定度 | 物理目录 | 铁律违规范围 |
|-------|------|--------|---------|-------------|
| **4（最外，可选）** | 产品消费层 | 最不稳定 | `apps/product_a/`、`frontend/` | 铁律不约束（外部消费者） |
| **3（外围）** | Adapter 全侧（驱动+被驱动+契约+共享） | 最不稳定 | `server/`、`agents/`、`interfaces/`、`infrastructure/`、`contracts/`、`shared/` | Rule 1-3：Adapter ↔ Core |
| **2（中间）** | Application Facade（静态编排） | 次稳定 | `application/`、`apps/product_b/facade.py` | Rule 4-6：Application ↔ Domain |
| **1（最内）** | Domain Core（双核心域） | 最稳定 | `domain/stable/`、`domain/dynamic/`、`domain/ports/` | Rule 7-9：Core 内部 + Core ↔ Contracts |

### 旧→新映射表（过渡期兼容）

| 原约定（从核心向外） | 新约定（从外到内边界对齐） | 角色 |
|---------------------|------------------------|------|
| 隐式 Layer 1 Adapter | **Layer 3** | Adapter 全侧（驱动+被驱动） |
| Layer 2 Application | **Layer 2**（不变） | 编排用例 |
| Layer 3 Domain Core | **Layer 1** | 业务规则核心 |
| Layer 4 消费层 | **Layer 4**（不变） | 最外层消费者 |

## 三层六边形架构（三核心角色簇）

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ Layer 4 — 产品消费层（可选，最外）                                            │
│                                                                              │
│  apps/product_a/（HTTP 远程消费）  frontend/（前端）                         │
│  通过 contracts.EnginePort 调用 Layer 3 Engine API                            │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │ HTTP / EnginePort (可选消费路径)
┌──────────────────────────────────▼───────────────────────────────────────────┐
│ Layer 3 — Adapter 全侧（外围，技术实现）                                      │
│                                                                              │
│ 【驱动侧】interfaces/cli  server/routers  adapters/cli_adapter  agents/      │
│ 【被驱动侧】infrastructure/postgres  event_bus  llm_gateway  knowledge  ...   │
│ 【契约层】contracts/ports.py ⭐跨层精简 Port 契约 (Application↔Domain)      │
│ 【共享】shared/* (config / database / observability)                         │
│                                                                              │
│  ⚠️ 硬边界① Adapter 禁止 import domain.services（只允许 Port 协议）          │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │ CoreFacadePort / DynamicPortBundle (构造注入)
┌──────────────────────────────────▼───────────────────────────────────────────┐
│ Layer 2 — Application Facade (中间，编排用例)                                │
│                                                                              │
│  application/use_cases/run_executor  agent_stream  dag_orchestrator          │
│  application/services/dag_orchestrator                                       │
│  apps/product_b/facade.py（进程内直调槽位）                                  │
│                                                                              │
│  ⚠️ 硬边界② 禁止 import infrastructure 内部实现 + domain.services，只能走 Port│
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │ CoreFacadePort / DynamicPortBundle (构造注入)
┌──────────────────────────────────▼───────────────────────────────────────────┐
│ Layer 1 — Domain Core (最内，双核心域，业务规则核心)                          │
│                                                                              │
│ ┌─ stable/ ────────────────────────────────────────────────────────────────┐ │
│ │ 稳定核心域 — 季度/年度级变化，唯一对外 Port 组 CoreFacadePort              │ │
│ │                                                                           │ │
│ │   PermissionPort(+set_role)  QuotaPort  ConsistencyPort                    │ │
│ │   DataModelPort  EngineServicePort  ToolRiskPort ⭐(第6组)                │ │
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

## 九条架构铁律（三层静态检查）

| # | 规则 | 说明 |
|---|------|------|
| 1 | Adapter/Agents → Core services 禁止 | `server/` `agents/` `adapters/` 禁止 import domain.*.services |
| 2 | Adapter/Agents → Infrastructure 禁止 | 只能通过 EngineOrchestrator 或 Port 协议 |
| 3 | Application → Core services 禁止 | Application 层禁止 import stable/services / dynamic/services |
| 4 | Application → dynamic 顶层 re-export 收紧 | 只能 import Port 协议和 DynamicPortBundle，不能 import DagPlanBuilder 等 Service |
| 5 | Application → stable 顶层 re-export 收紧 | 只能 import Port 协议和 CoreFacade，不能 import GovernanceEngine 等 Service |
| 6 | Stable → Dynamic 禁止 | 稳定域绝对不能 import 动态域 |
| 7 | Dynamic → stable/services 禁止 | 动态域只能通过 CoreFacadePort Port 协议访问稳定域 |
| 8 | Core 内部 → domain.services 顶层禁止 | 所有 Core 内部代码不能 import 老路径 |
| 9 | Core → contracts 基础设施层禁止 | Core 不能 import observability / llm / storage 等 |

**集成位置**：CI/CD GitHub Actions（必过关卡）+ pre-commit hook（本地提交拦截）
**豁免**：TYPE_CHECKING 块内 Port 协议 import 允许；services 实现即使在 TYPE_CHECKING 也禁止

## 目录结构

```
AgentPortCore/
├── contracts/                  # Layer 3 Adapter 契约层: 纯 Protocol 定义
│   ├── ports.py        #   跨层精简 Port 契约 (6 stable + 4 dynamic + Bundle)
│   ├── engine.py              #   EnginePort (create_run / stream_run / cancel / resume)
│   ├── dag_session.py          #   DagSessionPort (DAG 并行会话管理)
│   └── run.py / event.py / agent.py / exceptions.py
├── shared/                     # Layer 3 Adapter 共享基础设施
│   ├── config/                #   pydantic-settings 统一配置
│   ├── database/              #   asyncpg 连接池 + schema 常量
│   ├── engine_registry.py     #   entry_points 自动发现注册
│   └── observability/         #   OTel / Prometheus 管道
├── engine/                     # Layer 1 + Layer 2 + Layer 3 (Domain + App Facade + Adapter)
│   └── src/agentportcore/engine/
│       ├── domain/            # Layer 1 Domain Core (双核心域，最内)
│       │   ├── stable/        #   稳定核心域 — 6 Port 组 + CoreFacade
│       │   │   ├── ports/core_facade.py    #   Re-export 自 contracts.ports
│       │   │   └── services/core_facade_impl.py
│       │   ├── dynamic/       #   动态核心域 — 4 Port 组 + Bundle
│       │   │   ├── ports/port_groups.py    #   完整版 Protocol (含 PlanState)
│       │   │   └── services/port_group_impl.py
│       │   ├── services/      #   ⚠️ DEPRECATED — 2026-Q4 移除 (shim 层)
│       │   ├── entities/      #   DagPlan / DagSession / Run / ContentBlock / AgentManifest
│       │   ├── ports/         #   跨域 Port 协议
│       │   └── value_objects/ #   ComplexityLevel / TokenBudget / ...
│       ├── application/       # Layer 2 Application Facade (中间编排)
│       │   ├── services/dag_orchestrator.py
│       │   └── use_cases/run_executor.py / agent_stream.py / ...
│       ├── agents/            # ⭐ Layer 3 Adapter — LangGraph middleware + agent orchestration
│       ├── infrastructure/    # Layer 3 Adapter 被驱动侧实现
│       │   ├── postgres/      #   CAS Lease / RunRepository / SQLAlchemy / Alembic
│       │   ├── event_bus/     #   PG LISTEN/NOTIFY 事件流
│       │   ├── langgraph/     #   LangGraph runtime
│       │   ├── knowledge/     #   RAG 全管道
│       │   ├── llm_gateway/   #   多 Provider LLM 网关
│       │   └── federation/    #   跨节点联邦
│       ├── interfaces/        # Layer 3 Adapter 驱动侧接口
│       ├── server/            #   FastAPI Control Plane
│       ├── worker/            #   Data Plane Worker
│       └── architecture_boundary_checker.py  # 架构铁律静态检查器
├── apps/                       # Layer 4 产品消费层（可选，最外）
│   ├── product_a/             #   HTTP 远程消费引擎 API
│   └── product_b/             #   Layer 2 Facade 进程内直调槽位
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
plan.waves = [["node_0"], ["node_1", "node_2", "node_3"], ["verify"]]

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
uv run python -m agentportcore.engine.architecture_boundary_checker .
# → BOUNDARY CHECK: PASSED (0 violations)

# 全量测试
uv run pytest tests/ -q
# → 516 passed, 64 skipped, 0 failed
```

## 服务启动方式

项目共 4 个可独立启动的服务：

| 服务 | 模块路径 | 端口 | 说明 |
|------|---------|------|------|
| Engine API | `agentportcore.engine.server.main:app` | 5050 | 主 API 网关（内嵌 Worker 能力，单进程可覆盖后端全部） |
| Engine Worker | `agentportcore.engine.worker.main:app` | 5051 | 独立后台 Worker（分布式部署时单独启动） |
| Product A | `agentportcore.apps.product_a.server.main:app` | 5060 | Layer4 产品 BFF |
| Frontend Gateway | `pnpm dev:gateway` | 5180 | 前端 Vite dev gateway |

### 方式 1：直接运行 main.py（推荐开发时最方便）

每个服务入口文件都带 `if __name__ == "__main__"` 块，内部用 `uvicorn.run()` 启动：

```bash
cd engine/src
python -m agentportcore.engine.server.main      # Engine API :5050
python -m agentportcore.engine.worker.main     # Engine Worker :5051

cd apps/product_a/src
python -m agentportcore.apps.product_a.server.main   # Product A :5060
```

**原理**：入口文件内用 `Path(__file__).resolve().parent.parent` 推导包根目录作为 `reload_dirs`，监控整个包的 `.py` 文件变动触发热重载。

### 方式 2：uvicorn CLI

```bash
# Engine API
uv run uvicorn agentportcore.engine.server.main:app \
  --host 0.0.0.0 --port 5050 --reload \
  --reload-dir engine/src/agentportcore/engine

# Engine Worker
uv run uvicorn agentportcore.engine.worker.main:app \
  --host 0.0.0.0 --port 5051 --reload \
  --reload-dir engine/src/agentportcore/engine

# Product A
uv run uvicorn agentportcore.apps.product_a.server.main:app \
  --host 0.0.0.0 --port 5060 --reload \
  --reload-dir apps/product_a/src/agentportcore/apps/product_a
```

### 方式 3：Makefile 命令

```bash
make dev             # 一键全栈：api + worker + product-a + frontend-gateway
make backend-all     # 仅后端 3 个进程
make api             # 只起 Engine API
make worker          # 只起 Engine Worker
make product-a       # 只起 Product A
make frontend        # 只起 Frontend Gateway
make dc-up           # Docker Compose 全栈
```

### 方式 4：PyCharm Run Configuration（IDE 内启停 + Debug）

`.idea/runConfigurations/` 下预置 5 个配置：

| 配置名 | 类型 | 说明 |
|--------|------|------|
| `Engine API (5050)` | Python | 单启 API，支持 Debug 下断点 |
| `Engine Worker (5051)` | Python | 单启 Worker |
| `Product A (5060)` | Python | 单启 Product A |
| `Frontend Gateway (5180)` | Bash | pnpm dev:gateway |
| **`Dev All (Backend)`** | Python | **一键启动 4 个服务**（脚本见 `scripts/dev_all.py`） |

右上角下拉选 **Dev All (Backend)** → ▶️ 全部启动，Ctrl+C 全部停止。每个 Run Configuration 复用项目 `.venv` 解释器并自动加载 `.env`。

### reload_dirs 设计

入口文件不硬编码路径，而是用 `Path(__file__)` 推导，保证跨机器可用：

```python
_pkg_root = str(Path(__file__).resolve().parent.parent)
# server/main.py → parent.parent = agentportcore/engine/
# 改 agents/ / infrastructure/ / domain/ 任何子模块都会触发热重载
uvicorn.run(..., reload_dirs=[_pkg_root])
```

## 开发约定

1. **构造注入**：禁止 Service Locator 反模式，Port 依赖通过 `CoreFacade` / `DynamicPortBundle` 单例工厂构造注入
2. **Schema 物理隔离**：引擎表 `agentportcore`，产品表 `product_a`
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
| 数据库 | ParadeDB pg18 |
| ORM | SQLAlchemy 2.0 async |
| 包管理 | uv workspace (后端) / pnpm workspace (前端) |
| 可观测性 | OpenTelemetry / Prometheus |
| 协议 | MCP / A2A |
| 质量 | pytest 9 / pytest-asyncio / ruff / basedpyright |
## 文档导航

| 文档 | 内容 | 目标读者 |
|------|------|---------|
| [docs/ARCHITECTURE_QUICKSTART.md](docs/ARCHITECTURE_QUICKSTART.md) | 三层架构速记图 + 4 种代码示例 + Port 速查表 + 9 铁律 Checklist | 新开发者 / 快速上手 |
| [docs/ADR-001-port-protocol-source.md](docs/ADR-001-port-protocol-source.md) | `contracts/ports.py` 唯一权威 Port 契约源的决策记录 | 架构决策者 / Reviewer |
| [corenotes/scheme2-three-layer-hexagon-dynamic-core-domain.md](corenotes/scheme2-three-layer-hexagon-dynamic-core-domain.md) | 完整实施方案（Port 组设计、硬边界规则、LangGraph 集成路径） | 全量架构参考 |
| [frontend/packages/shared-lib/src/types/ports.ts](frontend/packages/shared-lib/src/types/ports.ts) | Port 协议 TypeScript 类型定义（1:1 映射 contracts） | 前端开发者 |