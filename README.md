# AgentPortCore

> 分布式多 Agent 编排平台 — **契约优先的双核心六边形架构（CFDCHA），短名 DCHA**。
> Domain Core 按变化速率拆分为 **stable + dynamic 双核心**，LangGraph 1.2.16 StateGraph 驱动完整编排层（UnifiedOrchestrator L1-L4 复杂度路由 + Wave 级并行 + OTel 全链路 Span），PostgreSQL 单库承担持久化 + CAS Lease + LISTEN/NOTIFY。

### 架构命名

| 层级 | 名称 | 场景 |
|------|------|------|
| **短名** | 双核心六边形架构 / Dual-Core Hexagonal Architecture (DCHA) | 日常讨论、代码注释 |
| **别名** | 双核心端口-适配器架构 / Dual-Core Ports and Adapters Architecture | 等价说法，DDD 社区语境 |
| **全名** | 契约优先的双核心六边形架构 / Contract-First Dual-Core Hexagonal Architecture (CFDCHA) | 正式文档、架构治理文件 |

> "六边形架构"和"端口-适配器架构"是同一模式的两个名字（Alistair Cockburn, 2005）：
> - 几何视角 → Hexagonal Architecture（六边形架构）
> - 实现视角 → Ports and Adapters Architecture（端口-适配器架构）
> 本项目 Domain Core 按变化速率拆分为 stable + dynamic 双核心，是对经典六边形架构的核心增强。

### Layer 编号约定（数字越小越基础，Layer 0 = 地基）

| Layer | 名称 | 物理目录 | 变化速率 | 铁律约束 |
|-------|------|---------|---------|---------|
| **4** | 产品消费层 | `apps/product_a/`、`frontend/` | 产品级（季度/年度） | 铁律不约束 |
| **3** | 适配器层 | `server/`、`agents/`、`interfaces/`、`infrastructure/`、`protocol/`、`adapters/` | 技术栈级 | Rule 1-3 |
| **2** | 应用门面层 | `application/`、`apps/product_b/facade.py` | 业务流级 | Rule 4-6 |
| **1** | 领域核心层 | `domain/stable/`、`domain/dynamic/`、`domain/ports/` | stable=季度, dynamic=周/日 | Rule 7-8 |
| **0** | 跨包契约层 | `contracts/`、`shared/` | 跨包级（最慢） | Rule 9（Core 不能反向依赖） |

依赖方向：`Layer 4 → 3 → 2 → 1 → 0`（单调递减）

---

## 契约优先的双核心六边形架构（Layer 0-4）

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ Layer 4 — 产品消费层（可选，最外）                                            │
│                                                                              │
│  apps/product_a/（HTTP 远程消费）  frontend/（前端）                         │
│  通过 contracts.EnginePort 调用 Layer 3 Engine API                            │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │ HTTP / EnginePort (可选消费路径)
┌──────────────────────────────────▼───────────────────────────────────────────┐
│ Layer 3 — 适配器层（外围，技术翻译）                                          │
│                                                                              │
│ 【入站方向】interfaces/cli  server/routers  adapters/cli_adapter  agents/   │
│ 【出站方向】infrastructure/postgres  event_bus  llm_gateway  knowledge  ...   │
│                                                                              │
│  ⚠️ 硬边界① 适配器层禁止 import domain.services（只允许 Port 协议）          │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │ CoreFacadePort / DynamicPortBundle (构造注入)
┌──────────────────────────────────▼───────────────────────────────────────────┐
│ Layer 2 — 应用门面层 (中间，编排用例)                                        │
│                                                                              │
│  application/use_cases/run_executor  agent_stream  dag_orchestrator          │
│  apps/product_b/facade.py（进程内直调槽位）                                  │
│                                                                              │
│  ⚠️ 硬边界② 禁止直连 infrastructure 内部实现 + domain.services，只能走 Port│
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │ CoreFacadePort / DynamicPortBundle (构造注入)
┌──────────────────────────────────▼───────────────────────────────────────────┐
│ Layer 1 — 领域核心层 (最内，stable + dynamic 双核心)                          │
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
└──────────────────────────────────┬──────────────────────────────────────────┘
                                   │ Domain 定义 Port Protocol
┌──────────────────────────────────▼───────────────────────────────────────────┐
│ Layer 0 — 跨包契约层（地基，contracts/ + shared/）                           │
│  变化最慢，被所有层依赖。先定义 Protocol，再实现 Adapter。                      │
└──────────────────────────────────────────────────────────────────────────────┘
```

## 九条架构铁律（DCHA 边界静态检查）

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
├── contracts/                  # Layer 0 跨包契约层: 纯 Protocol 定义（地基层）
│   ├── ports.py        #   跨层精简 Port 契约 (6 stable + 4 dynamic + Bundle)
│   ├── engine.py              #   EnginePort (create_run / stream_run / cancel / resume)
│   ├── dag_session.py          #   DagSessionPort (DAG 并行会话管理)
│   └── run.py / event.py / agent.py / exceptions.py
├── shared/                     # Layer 0 跨包契约层: 共享基础设施
│   ├── config/                #   pydantic-settings 统一配置
│   ├── database/              #   asyncpg 连接池 + schema 常量
│   ├── engine_registry.py     #   entry_points 自动发现注册
│   └── observability/         #   OTel / Prometheus 管道
├── engine/                     # Layer 1 + Layer 2 + Layer 3 (Domain Core + App Facade + Adapter)
│   └── src/agentportcore/engine/
│       ├── domain/            # Layer 1 领域核心层 (双核心域，最内)
│       │   ├── stable/        #   稳定核心域 — 6 Port 组 + CoreFacade
│       │   │   ├── ports/core_facade.py    #   Re-export 自 contracts.ports
│       │   │   └── services/core_facade_impl.py
│       │   ├── dynamic/       #   动态核心域 — 4 Port 组 + Bundle
│       │   │   ├── ports/port_groups.py    #   完整版 Protocol (含 PlanState)
│       │   │   └── services/port_group_impl.py
│       │   ├── entities/      #   DagPlan / DagSession / Run / ContentBlock / AgentManifest
│       │   ├── ports/         #   跨域 Port 协议
│       │   └── value_objects/ #   ComplexityLevel / TokenBudget / ...
│       ├── application/       # Layer 2 应用门面层 (中间编排)
│       │   ├── services/dag_orchestrator.py
│       │   └── use_cases/run_executor.py / agent_stream.py / ...
│       ├── agents/            # ⭐ Layer 3 适配器层 — LangGraph middleware + agent orchestration (入站方向)
│       ├── infrastructure/    # Layer 3 适配器层出站方向实现
│       │   ├── postgres/      #   CAS Lease / RunRepository / SQLAlchemy / Alembic
│       │   ├── event_bus/     #   PG LISTEN/NOTIFY 事件流
│       │   ├── langgraph/     #   LangGraph runtime
│       │   ├── knowledge/     #   RAG 全管道
│       │   ├── llm_gateway/   #   多 Provider LLM 网关
│       │   └── federation/    #   跨节点联邦
│       ├── interfaces/        # Layer 3 适配器层驱动侧接口 (CLI + MCP Client)
│       ├── protocol/          # ⭐ Layer 3 协议暴露层 — AG-UI / A2A / MCP 三层协议栈（AAIF 治理）
│       │   ├── mcp_server.py  #   MCP Server（Streamable HTTP / SSE / stdio）
│       │   ├── mcp_stdio.py   #   MCP 本地嵌入式 stdio 传输
│       │   ├── a2a.py         #   A2A Agent ↔ Agent Task 协议 + Agent Card
│       │   ├── a2a_trace.py   #   A2A 分布式追踪上下文
│       │   └── ag_ui.py       #   AG-UI Agent ↔ User 事件流（12 种事件映射）
│       ├── server/            #   FastAPI Control Plane
│       ├── startup/           #   启动编排（含 protocol.init_protocol_stack）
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

## Swarm V20 — PG 驱动的动态路由体系

SwarmV20Agent 是 AgentPortCore v0.32+ 的**默认推荐编排引擎**，核心设计是"配置即路由"：路由决策不再由硬编码规则 / LLM 判定，而是完全由 PostgreSQL 中的配置表驱动。

### 启用方式

```bash
export AGENTPORTCORE_SWARM_V20_MODE=on
# 启动后所有 /v1/runs/create 请求自动路由到 SwarmV20Agent
```

### 配置驱动的三张核心表

```
agentportcore.swarm_v20_settings       — 全局调度 / 并行 / 热重载开关
agentportcore.parallel_groups_v20      — Agent 并行分组 + tool_acl 裁剪
agentportcore.agent_prompts_v20        — 每个 Agent 的动态 prompt 模板
```

### 四种路由场景

| 层级 | 场景 | LangGraph 原语 | 判定依据 |
|------|------|----------------|----------|
| L1 | 简单对话 | `create_react_agent` 单 Agent | 复杂度判定为 trivial |
| L2 | 串行子任务 | `Command(goto=..., graph=PARENT)` + `create_handoff_tool` | 任务依赖链 |
| L3 | 并行 fan-out | `Send()` 动态 fan-out + `tool_acl` 按 group 裁剪 | parallel_groups_v20 启用的组 |
| L4 | 深度编排 | DeepAgentsOrchestrator 适配器 + deep_agent | complexity_level ≥ deep |

### 热重载管道（PG LISTEN/NOTIFY + Redis Pub/Sub）

```
PUT /v1/parallel-groups/{id}
  → db.write_session() 更新 PG 表
  → trigger_pg_notify() 发送 NOTIFY swarm_v20_config_changed
  → 所有 worker 的 config_hotloader LISTEN 到
  → 30s TTL 缓存失效 → 下一次 run 自动生效（无需重启）
```

### 前端管理面板

管理后台 → Agents 页面，三个 Tab 分别对应：
- **Agent List** — 注册的所有 Agent
- **Swarm V20 — Parallel Groups** — 在线编辑 agent_slugs / tool_acl / enabled / priority
- **Swarm V20 — Agent Prompts** — 在线编辑 prompt_template / is_active

保存时后端自动触发 `pg_notify`，所有 worker **30 秒内**热更新。

### 路由模式与灰度

`swarm_v20_mode` 支持四种灰度模式（默认 `on`）：

| 模式 | 行为 | 适用场景 |
|------|------|----------|
| `on` | 100% 请求走 SwarmV20Agent | 全量生产（默认值） |
| `canary` | 按 `thread_id hash % 100 < canary_percent` 百分比分流 | 渐进式放量 |
| `shadow` | 主路径走旧架构 + 后台 asyncio 异步跑 swarm_v20 做双轨 diff | 预发验证 |
| `off` | 完全走旧 MetaAgentRouterV2 单 Agent | 极特殊回滚 |

### 旧架构废弃状态

- **旧 `swarm.router.SwarmRouter` v1 已于 2026-11-03 物理删除**（源码文件已删，stub 仅保留 lazy NotImplementedError 防 pkgutil 扫描崩溃）
- `run_executor` 两条旧路径 `_execute_swarm_run` / `_execute_handoff_plan` 已硬废弃
- `MetaAgentRouterV2` 不是废弃对象 — 它是 swarm_v20 route_node 内部使用的**复杂度判定核心**（L1/L3/L4），正常保留
- Alembic `env.py` 已修复 `search_path TO agentportcore, public`，所有 V20 表创建 / stamp 正常

## 开放协议生态（Layer 3 protocol/）

AgentPortCore 遵循 Linux Foundation **AAIF**（Agent AI Foundation）治理框架，以三层协议模型对外暴露能力。**所有协议默认启用**，通过 `.env` 开关控制：

```
┌─────────────────────────────────────────────────────┐
│  AG-UI   Agent ↔ User    人机交互事件流（SSE）      │
│  A2A     Agent ↔ Agent   多 Agent 协调 Task 协议    │
│  MCP     Agent ↔ Tool    工具/数据暴露（3 种传输）   │
└─────────────────────────────────────────────────────┘
   内部统一：LangGraph StateGraph + Asyncio 调度 + PG
```

### MCP (Model Context Protocol)

| 维度 | 实现 |
|------|------|
| 暴露能力 | `tools`（可执行函数，Agent 也可作为 tool 暴露）· `resources`（知识库/图谱/运行状态）· `prompts`（预定义提示模板 JSON Schema） |
| 传输层 | **Streamable HTTP**（2026 RC，支持 LB round-robin）· SSE Server-Sent Events（传统模式）· stdio（本地嵌入式） |
| AAIF 合规 | 工具权限审计 · JSON Schema 参数校验 · 租户隔离（注入 tenant_id 到 request context）· 速率限制（按租户/按工具维度） |
| 配置开关 | `MCP_ENABLED=true`（默认） / `MCP_SERVER_TRANSPORT=streamable_http` / `MCP_AGENT_ADDRESSING_ENABLED=true` |
| 代码入口 | `protocol/mcp_server.py` · `protocol/mcp_stdio.py` · `interfaces/mcp_client.py` |
| 内置多模态工具 | `agentportcore_multimodal_ocr` / `vision_analyze` / `table_extract` / `generate_image` / `transcribe`（复用 `DefaultMultimodalProvider`，带熔断降级） |
| 外置 MCP 服务 | `mcp_ecosystem/` — 基于官方 `mcp` SDK 的独立多模态 MCP Server，支持 stdio / Streamable HTTP 传输，启动：`make mcp-server-start`（stdio）或 `make mcp-server-start-http`（HTTP :8765） |

### A2A (Agent-to-Agent)

| 维度 | 实现 |
|------|------|
| 核心模型 | `A2ATaskStatus` 6 态生命周期：`submitted → working → input-required → completed / failed / canceled` |
| Agent Card | 内部 Agent 自动注册为 `A2AAgentSkill`，支持 `build_internal_agent_cards()` 批量构建 |
| 分布式追踪 | `a2a_trace.py` 注入 trace context 跨节点传播 |
| 配置开关 | `A2A_ENABLED=true`（默认） / `A2A_TRACE_CONTEXT_ENABLED=true` |
| 代码入口 | `protocol/a2a.py` · `protocol/a2a_trace.py` · `domain/ports/a2a_task_repository.py` |

### AG-UI (Agent-User Interaction)

| 维度 | 实现 |
|------|------|
| 标准事件映射 | 12 种内部事件 → AG-UI 标准事件（见 `protocol/ag_ui.py:6-23` 映射表） |
| 事件模型 | EventSourceMessage 格式（`event` + `data` + 可选 `id` + 可选 `retry`） |
| 输出通道 | `agui_event_bus` Singleton — 统一事件归一化，Server-Sent Events 推送到前端 |
| 配置开关 | `AGUI_ENABLED=true`（默认） |
| 代码入口 | `protocol/ag_ui.py` |

### Skills 技能市场

| 维度 | 实现 |
|------|------|
| 核心能力 | `SkillRepositoryPort` — 技能注册 / 发现 / 版本管理 / 执行授权 |
| Use Case | `application/use_cases/skill_market.py` — 技能检索 + 能力匹配 + 执行编排 |
| 持久化 | PostgreSQL `skill_repository_adapter.py` |
| 配置开关 | `SKILL_MARKET_ENABLED=true`（默认） |

### 启动日志示例（协议栈自检）

```
INFO  MCP Server enabled: transport=streamable_http               # 3 tools, 2 resources, 1 prompts
INFO  A2A Service enabled: 3 agent cards                          # 内建 Agent 自动注册
INFO  AG-UI protocol layer enabled (standardizing event streams)  # 12 种事件归一化
```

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

## Engine API 端点概览（:5050）

FastAPI 路由全部挂载在 `/v1` 前缀下，Swagger UI: `http://localhost:5050/docs`。

| Router | 路径前缀 | 核心端点 | 说明 |
|--------|---------|---------|------|
| **core** | `/v1/agents` `/v1/runs` `/v1/threads` | 注册表、Run CRUD、Thread、消息 | Agent 注册 → 调度执行 → 会话消息全链路 |
| **flows** | `/v1/flows` `/v1/collaborations` `/v1/checkpoints` | Flow CRUD + 运行、Collaboration 状态机、Checkpoint 保存/恢复 | LangGraph DAG 执行、多 Agent 平级协作、线程持久化 |
| **agent_config** | `/v1/agent-configs` | CRUD + `list-visible` (ACL 四种可见性) + `resolve-context` + `set-default` + OCC 409 | Agent 配置实例级管理，支持 ShareScope private/department/tenant/public 四种可见性 |
| **knowledge** | `/v1/kbs` `/v1/search` | KB CRUD、文件上传、chunk 操作、向量搜索、图谱 | ParadeDB + pgvector 持久化 |
| **advanced** | `/v1/market` `/v1/evaluations` `/v1/federation` | 市场匹配、评估运行、联邦节点注册/远程调用 | Agent 市场、离线评估、跨引擎联邦 |
| **observability** | `/v1/otel` `/v1/metrics` `/v1/blackboard` `/v1/hitl` | Trace/Span 查询、Prometheus 导出、Blackboard 快照、人工审批 | OpenTelemetry + HITL 护栏 |
| **protocol** | `/v1/mcp` `/v1/a2a` | MCP 协议入口 (Streamable HTTP) + A2A Task 协议 | 开放协议生态 |
| **platform** | `/v1/scheduler` `/v1/admin` `/v1/security` `/v1/governance` | 调度器 stats、管理员快照、四层安全门控、治理评估 | 运维/安全视角 |
| **tools** | `/v1/tools` `/v1/toolboxes` `/v1/graph` | 工具注册、Toolbox 版本管理、知识图谱查询/遍历/导入 | 工具与图谱 |

**agent_config REST API 完整端点**（融合方案第二批新增）:

```
POST   /v1/agent-configs                         # 创建实例
GET    /v1/agent-configs/{instance_id}           # 取单个
PUT    /v1/agent-configs/{instance_id}           # 更新 (OCC: expected_version 不匹配 → 409)
DELETE /v1/agent-configs/{instance_id}           # 删除
POST   /v1/agent-configs/list-visible            # ACL 过滤 (tenant_id + user_id + department_id)
PUT    /v1/agent-configs/{instance_id}/set-default   # 租户级默认实例
POST   /v1/agent-configs/{instance_id}/resolve-context  # 合并 manifest overrides → 最终上下文
```

**ShareScope 四种可见性**: `private` (仅 owner + allowed_users), `department` (department_id 必须匹配 allowed_depts 且非空), `tenant` (同租户所有用户), `public` (跨租户所有用户可见)。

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
| 协议生态 | **MCP** (Model Context Protocol, Streamable HTTP/SSE/stdio) · **A2A** (Agent-to-Agent, Task 协议 + Agent Card) · **AG-UI** (Agent-User Interaction, 12 种事件流) · **Skills** (技能市场, Port + UseCase 全栈) · 全部经 **AAIF** 治理框架合规（权限审计 / 租户隔离 / 速率限制） |
| 联邦 | FederationRouter P2P 跨节点远程调用（可选，默认关闭） |
| 质量 | pytest 9 / pytest-asyncio / ruff / basedpyright |
## 文档导航

| 文档 | 内容 | 目标读者 |
|------|------|---------|
| [docs/ARCHITECTURE_QUICKSTART.md](docs/ARCHITECTURE_QUICKSTART.md) | 三层架构速记图 + 4 种代码示例 + Port 速查表 + 9 铁律 Checklist | 新开发者 / 快速上手 |
| [docs/ADR-001-port-protocol-source.md](docs/ADR-001-port-protocol-source.md) | `contracts/ports.py` 唯一权威 Port 契约源的决策记录 | 架构决策者 / Reviewer |
| [corenotes/scheme2-three-layer-hexagon-dynamic-core-domain.md](notes/archive/scheme2-three-layer-hexagon-dynamic-core-domain.md) | 完整实施方案（Port 组设计、硬边界规则、LangGraph 集成路径） | 全量架构参考 |
| [frontend/packages/shared-lib/src/types/ports.ts](frontend/packages/shared-lib/src/types/ports.ts) | Port 协议 TypeScript 类型定义（1:1 映射 contracts） | 前端开发者 |