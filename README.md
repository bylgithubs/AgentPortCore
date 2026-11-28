# AgentPortCore

> 分布式多 Agent 编排平台 — **唯一编排架构：双态编排（DualState Orch）**。
> 「双态」= **静态确定态**（外层固定 Workflow 外壳 + PlanMemory 缓存 + 固定 DAG 模板）+ **动态自主态**（Swarm 多 Agent 自主规划），由 `build_plan_tiered` 四级阶梯规划按需切换、模板优先、Swarm 兜底；外层 Workflow-Led 主骨架（trigger→plan→security_gate→approval→execute→closure）对两种内核路径统一收口。
> 代码组织采用 **契约优先的双核心六边形结构**（Domain Core 按变化速率拆分为 stable + dynamic），运行时配套 **认知记忆分层架构**（core / semantic / episodic / procedural / session / working 六层）和 **输入输出结构化契约**（RunInputPayload + ContentBlock），PostgreSQL 单库承担持久化 + Compare-And-Swap（CAS）Lease + LISTEN/NOTIFY。

### 架构命名

| 层级 | 名称 | 场景 |
|------|------|------|
| **唯一编排架构** | 双态编排 / DualState Orch | 项目唯一编排架构，正式文档、对外表述（见 `notes/20261125-4-唯一编排架构-双态编排.md`） |
| **代码结构** | 契约优先的双核心六边形架构 / Contract-First Dual-Core Hexagonal Architecture (CFDCHA) | 代码分层组织（stable + dynamic 双核心域 + 端口-适配器），非编排架构名 |

> "六边形架构"和"端口-适配器架构"是同一模式的两个名字（Alistair Cockburn, 2005）：
> - 几何视角 → Hexagonal Architecture（六边形架构）
> - 实现视角 → Ports and Adapters Architecture（端口-适配器架构）
> 本项目 Domain Core 按变化速率拆分为 stable + dynamic 双核心，是对经典六边形架构的核心增强；该结构用于代码组织，项目的编排架构统一为「双态编排（DualState Orch）」。

### 术语与缩写

本文档英文名词统一遵循「先展示英文全称，再使用缩写」：各缩写的英文全称首次出现于下表（编排架构「双态编排 / DualState Orch」、代码结构 CFDCHA 见上一节），正文随后使用缩写。

| 缩写 | 英文全称 | 中文说明 |
|------|---------|---------|
| A2A | Agent-to-Agent | Agent 间协作协议 |
| AAIF | Agent AI Foundation | Agent AI 基金会（协议治理框架） |
| ACL | Access Control List | 访问控制列表 |
| ADR | Architecture Decision Record | 架构决策记录 |
| AG-UI | Agent-User Interaction | Agent 与用户交互协议 |
| API | Application Programming Interface | 应用程序编程接口 |
| AST | Abstract Syntax Tree | 抽象语法树 |
| BFF | Backend For Frontend | 服务于前端的后端 |
| CAS | Compare-And-Swap | 比较并交换（并发原语） |
| CI/CD | Continuous Integration / Continuous Delivery | 持续集成 / 持续交付 |
| CLI | Command Line Interface | 命令行界面 |
| CRUD | Create, Read, Update, Delete | 增删改查 |
| DAG | Directed Acyclic Graph | 有向无环图 |
| DDD | Domain-Driven Design | 领域驱动设计 |
| DI | Dependency Injection | 依赖注入 |
| DTO | Data Transfer Object | 数据传输对象 |
| e2e | End-to-End | 端到端 |
| HITL | Human-In-The-Loop | 人在回路 |
| HTTP | HyperText Transfer Protocol | 超文本传输协议 |
| ISO | International Organization for Standardization | 国际标准化组织 |
| JSON | JavaScript Object Notation | 轻量级数据交换格式 |
| JWT | JSON Web Token | 基于 JSON 的访问令牌 |
| K8s | Kubernetes | 容器编排系统 |
| KB | Knowledge Base | 知识库 |
| LB | Load Balancer | 负载均衡器 |
| LLM | Large Language Model | 大语言模型 |
| MCP | Model Context Protocol | 模型上下文协议 |
| MIME | Multipurpose Internet Mail Extensions | 多用途互联网邮件扩展（用于标识内容类型） |
| OCC | Optimistic Concurrency Control | 乐观并发控制 |
| OCR | Optical Character Recognition | 光学字符识别 |
| ORM | Object-Relational Mapping | 对象关系映射 |
| OTel | OpenTelemetry | 可观测性标准（Trace / Metrics / Logs） |
| P2P | Peer-to-Peer | 点对点 |
| PG | PostgreSQL | 关系型数据库 |
| PII | Personally Identifiable Information | 个人身份信息 |
| PR | Pull Request | 合并请求 |
| RAG | Retrieval-Augmented Generation | 检索增强生成 |
| REST | Representational State Transfer | 表述性状态转移（一种 API 架构风格） |
| SDK | Software Development Kit | 软件开发工具包 |
| SLA | Service Level Agreement | 服务等级协议 |
| SSE | Server-Sent Events | 服务器推送事件 |
| TTL | Time To Live | 生存时间 |
| URL | Uniform Resource Locator | 统一资源定位符 |
| UTC | Coordinated Universal Time | 协调世界时 |


## 十条架构铁律（代码边界静态检查）

| # | 规则 | 说明 |
|---|------|------|
| 1 | adapter_no_domain_services | `server/` `agents/` `adapters/` `interfaces/` `protocol/` 禁止 import domain.*.services |
| 2 | application_no_domain_services | `application/` 禁止 import domain.*.services |
| 3 | adapter_no_dynamic_service_reexport | Adapter 层只能从 `domain.dynamic` 顶层 import Port 协议 / 工厂 / DTO，不能 import Service |
| 4 | application_no_dynamic_service_reexport | Application 层只能 import Port 协议和 DynamicPortBundle，不能 import DagPlanBuilder 等 Service |
| 5 | adapter_no_stable_service_reexport | Adapter 层只能从 `domain.stable` 顶层 import CoreFacadePort 相关符号，不能 import GovernanceEngine 等 Service |
| 6 | application_no_stable_service_reexport | Application 层只能 import Port 协议和 CoreFacade，不能 import GovernanceEngine 等 Service |
| 7 | stable_no_dynamic | 稳定域绝对不能 import 动态域 |
| 8 | dynamic_no_stable_internal | 动态域只能通过 CoreFacadePort Port 协议访问稳定域，禁止 import stable.services |
| 9 | core_no_domain_services_top | Core 内部所有代码不能 import `domain.services` 老路径（必须分流到 stable/dynamic） |
| 10 | core_no_contracts_infra | Core 不能 import contracts.llm / storage / auth / knowledge（contracts.observability 是 shared 横切，允许） |

**集成位置**：CI/CD GitHub Actions（必过关卡）+ pre-commit hook（本地提交拦截）
**豁免**：`startup/` 目录（Service 注册 bootstrap）、`deps.py`（DI 工厂）、`contracts.observability`（shared 横切）、TYPE_CHECKING 块内 Port 协议 import 允许；services 实现即使在 TYPE_CHECKING 也禁止


### Layer 编号约定（数字越小越基础，Layer 0 = 地基）

| Layer | 名称 | 物理目录 | 变化速率 | 铁律约束 |
|-------|------|---------|---------|---------|
| **4** | 产品消费层 | `apps/product_a/`、`frontend/` | 产品级（季度/年度） | 铁律不约束 |
| **3** | 适配器层 | `server/`、`agents/`、`interfaces/`、`infrastructure/`、`protocol/`、`adapters/`、`orchestrator/`、`planning/` | 技术栈级 | Rule 1-3 |
| **2** | 应用门面层 | `application/` | 业务流级 | Rule 4-6 |
| **1** | 领域核心层 | `domain/stable/`、`domain/dynamic/`、`domain/ports/`、`domain/entities/` | stable=季度, dynamic=周/日 | Rule 7-9 |
| **0** | 跨包契约层 | `contracts/`、`shared/` | 跨包级（最慢） | Rule 10（Core 不能反向依赖） |

依赖方向：`Layer 4 → 3 → 2 → 1 → 0`（单调递减）

---

## 契约优先的双核心六边形架构（Layer 0-4）

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ Layer 4 — 产品消费层（可选，最外）                                            │
│                                                                              │
│  apps/product_a/（HTTP 远程消费）  frontend/                                  │
│  通过 contracts.EnginePort 调用 Layer 3 Engine API                            │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │ HTTP / EnginePort (可选消费路径)
┌──────────────────────────────────▼───────────────────────────────────────────┐
│ Layer 3 — 适配器层（外围，技术翻译 + 编排运行时）                              │
│                                                                              │
│ 【入站方向】interfaces/cli  server/routers  agents/                           │
│ 【编排运行时】orchestrator/（双态编排） planning/（四级阶梯）                 │
│ 【出站方向】infrastructure/postgres  event_bus  llm_gateway  knowledge  ...  │
│ 【协议暴露】protocol/（MCP / A2A / AG-UI）                                    │
│                                                                              │
│  ⚠️ 硬边界① 适配器层禁止 import domain.services（只允许 Port 协议）          │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │ CoreFacadePort / DynamicPortBundle (构造注入)
┌──────────────────────────────────▼───────────────────────────────────────────┐
│ Layer 2 — 应用门面层 (中间，编排用例)                                        │
│                                                                              │
│  application/use_cases/run_executor  agent_stream  dag_orchestrator  ...     │
│  application/deps.py（DI 工厂）                                             │
│                                                                              │
│  ⚠️ 硬边界② 禁止直连 infrastructure 内部实现 + domain.services，只能走 Port │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │ CoreFacadePort / DynamicPortBundle (构造注入)
┌──────────────────────────────────▼───────────────────────────────────────────┐
│ Layer 1 — 领域核心层 (最内，stable + dynamic 双核心)                          │
│                                                                              │
│ ┌─ stable/ ────────────────────────────────────────────────────────────────┐ │
│ │ 稳定核心域 — 季度/年度级变化，唯一对外 Port 组 CoreFacadePort              │ │
│ │                                                                           │ │
│ │   PermissionPort  QuotaPort  ConsistencyPort  DataModelPort               │ │
│ │   EngineServicePort  ToolRiskPort                                         │ │
│ │                                                                           │ │
│ │   services/core_facade_impl.py  ← 唯一稳定域对外入口                       │ │
│ │                                                                           │ │
│ │  ⚠️ 硬边界③ stable 禁止 import dynamic（禁止反向依赖）                    │ │
│ └───────────────────────────────────────────────────────────────────────────┘ │
│                                                                              │
│ ┌─ dynamic/ ────────────────────────────────────────────────────────────────┐ │
│ │ 动态核心域 — 周/日/运行时级变化，4 组 Port 聚合 DynamicPortBundle          │ │
│ │                                                                           │ │
│ │   PlanningPort       ← DAG 计划生命周期（粗粒度 + 细粒度节点 CRUD）        │ │
│ │   DynamicCollaborationPort ← 执行模式分发 + 协作/联邦路由                  │ │
│ │   SemanticPort       ← ComplexityEstimator + intent 分类 + agent 匹配     │ │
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

## 目录结构

```
AgentPortCore/
├── contracts/                  # Layer 0 跨包契约层: 纯 Protocol 定义（地基层）
│   ├── ports.py                #   6 stable + 4 dynamic + NativePlannerPort + Bundle
│   ├── engine.py               #   EnginePort (create_run / stream_run / cancel / resume)
│   ├── dag_session.py          #   DagSessionPort (DAG 并行会话管理)
│   ├── orchestration.py        #   编排契约
│   ├── knowledge.py            #   知识库契约
│   ├── multimodal.py           #   多模态契约
│   └── run.py / event.py / agent.py / exceptions.py / ...
├── shared/                     # Layer 0 跨包契约层: 共享基础设施
│   ├── config/                 #   pydantic-settings 统一配置
│   ├── database/               #   asyncpg 连接池 + schema 常量
│   ├── engine_registry.py      #   entry_points 自动发现注册
│   ├── logging/                #   loguru 统一日志
│   └── observability/          #   OTel / Prometheus 管道
├── engine/                     # Layer 1 + Layer 2 + Layer 3 (Domain Core + App Facade + Adapter)
│   └── src/agentportcore/engine/
│       ├── domain/             # Layer 1 领域核心层 (双核心域，最内)
│       │   ├── stable/         #   稳定核心域 — 6 Port 组 + CoreFacade
│       │   │   ├── ports/core_facade.py
│       │   │   └── services/   #   core_facade_impl / governance / token_governor / auth_service / ...
│       │   ├── dynamic/        #   动态核心域 — 4 Port 组 + Bundle
│       │   │   ├── ports/port_groups.py
│       │   │   └── services/   #   port_group_impl / plan_compiler / bounded_collaboration / complexity_estimator / main_workflow / workflow_nodes / dynamic_execution_mode / subflow_executor / time_travel / ...
│       │   ├── entities/       #   DagPlan / DagSession / Run / RunInputPayload / ContentBlock / PlanTree / Supervisor / ...
│       │   ├── ports/          #   跨域 Port 协议 (40+ 端口)
│       │   └── value_objects/  #   ComplexityLevel / TokenBudget / RunStatus / ...
│       ├── application/        # Layer 2 应用门面层 (中间编排)
│       │   ├── engine_orchestrator.py
│       │   ├── deps.py         #   DI 工厂（唯一允许 domain.service 访问入口）
│       │   └── use_cases/      #   run_executor / agent_stream / dag_plan / flow_run / ...
│       ├── orchestrator/       # Layer 3 编排运行时 — 仅保留被主路径复用的子模块（旧 unified_orchestrator 已下线）
│       │   ├── complexity_evaluator.py    #   ComplexityEvaluator 统一复杂度判定（主路径复用）
│       │   ├── security_gate.py          #   四层安全闸门（主路径复用）
│       │   ├── clarify.py                #   澄清对话（主路径复用）
│       │   ├── conflict_negotiation.py   #   资源冲突协商（主路径复用）
│       │   └── time_travel.py            #   时间旅行回溯
│       ├── planning/           # ⭐ Layer 3 规划管道 — 25+ 模块
│       │   ├── execution_service.py  llm_gateway.py  models.py
│       │   ├── preflight.py  validator.py  quality_gate.py
│       │   ├── plan_memory_service.py  plan_learning.py  task_decomposition.py  bounded_collaboration.py
│       │   └── ...
│       ├── agents/             # Layer 3 适配器层 — Agent 实现 + LangGraph middleware
│       │   ├── swarm_v20/      #   双态编排 tier3 动态自主态执行组件（PG 配置驱动路由）
│       │   ├── memory/         #   ⭐ 认知记忆分层架构 (orchestrator / semantic / episodic / procedural / core / session / working + distiller / dedup / quality / critic / poisoning_guard / audit / tools)
│       │   ├── tools/          #   Agent 工具集
│       │   ├── workspaces/     #   Agent 工作空间
│       │   ├── chatbot/ legal/ critic/ risk/ researcher/ subagent/
│       │   └── middlewares/ skills/
│       ├── infrastructure/     # Layer 3 适配器层出站方向实现
│       │   ├── postgres/       #   CAS Lease / RunRepository / SQLAlchemy / Alembic
│       │   ├── event_bus/      #   PG LISTEN/NOTIFY 事件流
│       │   ├── langgraph/      #   LangGraph runtime 注册
│       │   ├── knowledge/      #   RAG 全管道 (parsers/chunking/retrieval/vector/graph)
│       │   ├── llm_gateway/    #   多 Provider LLM 网关
│       │   ├── asyncio_scheduler/  # 自研 Asyncio 调度器
│       │   ├── checkpoint/     #   LangGraph AsyncPostgresSaver
│       │   ├── object_store/   #   本地/MinIO/S3 对象存储
│       │   ├── multimodal/     #   OCR / Vision / Image Gen
│       │   ├── observability/  #   OTel + Prometheus
│       │   ├── federation/     #   跨节点联邦
│       │   └── cache/ audit/ sandbox/ webhook/ embeddings/ rerankers/ document/ memory/ repo/ pg_listen/
│       ├── protocol/           # ⭐ Layer 3 协议暴露层 — AG-UI / A2A / MCP 三层协议栈（AAIF 治理）
│       │   ├── mcp_server.py   #   MCP Server（Streamable HTTP / SSE / stdio）
│       │   ├── mcp_stdio.py    #   MCP 本地嵌入式 stdio 传输
│       │   ├── a2a.py          #   A2A Agent ↔ Agent Task 协议 + Agent Card
│       │   ├── a2a_trace.py    #   A2A 分布式追踪上下文
│       │   ├── ag_ui.py        #   AG-UI Agent ↔ User 事件流（12 种事件映射）
│       │   └── protocol_aligner.py  # 协议对齐器
│       ├── interfaces/         # Layer 3 适配器层驱动侧接口 (CLI + MCP Client)
│       ├── server/             #   FastAPI Control Plane
│       │   ├── routers/        #   13 个 API Router + 1 Protocol Router
│       │   └── startup/        #   启动编排（含 protocol.init_protocol_stack）
│       ├── worker/             #   Data Plane Worker
│       ├── config/             #   pydantic-settings 配置
│       ├── sdk/                #   Python SDK Client
│       └── architecture_boundary_checker.py  # 架构铁律静态检查器
├── apps/                       # Layer 4 产品消费层（可选，最外）
│   └── product_a/              #   HTTP 远程消费引擎 API
├── eval/                       # 评测集体系（L1/L2/L3 三层 + 项目评估指标 + CI 门禁）
│   ├── datasets/               #   l1/ l2/ l3/ 数据集（JSONL 样本 + 黄金轨迹）
│   ├── runner.py               #   调度三层评测 + 聚合得分 + 产出报告
│   ├── diff_engine.py          #   L1 黄金轨迹差分（纯确定性）
│   ├── dimensions.py           #   项目评估指标（唯一事实来源）/ 权重 / 归一化
│   ├── scripts/                #   数据生成 / 增量 / 校验 / 漂移监控
│   └── reports/                #   latest.json / verify.json / distribution_*.json
├── mcp_ecosystem/              # 外置多模态 MCP Server（独立进程）
│   └── tools/                  #   ocr / vision / image_gen / system
├── frontend/                   # pnpm workspace（admin-console / product-a / product-b）
├── docs/                       # 架构文档 + ADR + CHANGELOG
├── alembic.ini / engine/alembic/
├── docker-compose.yml / docker-compose.dev.yml / docker-compose.prod.yml
├── pyproject.toml              # uv workspace (contracts / shared / engine / apps / mcp_ecosystem)
├── Makefile                    # 本地开发 & 运维命令
├── .pre-commit-config.yaml     # 含 architecture-boundary-check + pytest
└── .github/workflows/          # ci.yml（架构铁律必过） + eval.yml（评测门禁）
```

## 编排引擎 — 双态编排（DualState Orch）

AgentPortCore 的默认编排引擎为 **双态编排（DualState Orch）**（完整说明见下节「双态编排：静态确定态 + 动态自主态」）：

- **主执行入口**：`application/use_cases/run_executor.py::execute_run(run_id)`
- **外层固定骨架**：`domain/dynamic/services/main_workflow.py`（`MainWorkflowBuilder` 构建 `FlowDefinition`，链路 `trigger → plan → security_gate → approval → execute → closure`，`sla_monitor` 为后台守护节点）
- **内核动态 DagPlan**：`application/use_cases/dag_exec.py::execute_dag_with_replan`（PlanCompiler 编译期预检 ScopeGuard / FederationRouter / 资源冲突检测与协商；PlanMemory 缓存与固定 DAG 模板；Swarm V20 动态兜底）
- **`orchestrator/` 目录**：仅保留被主路径复用的子模块（`complexity_evaluator` / `security_gate` / `clarify` / `conflict_negotiation` / `time_travel`）；旧 `unified_orchestrator` 实验路径及其独立 `/orchestrator/run`、`/supervisor/loop*` 端点已整体下线，仅保留 `/orchestrator/assess` 复杂度评估端点。

### 复杂度路由（L1-L4）

`ComplexityEvaluator.evaluate()`（`orchestrator/complexity_evaluator.py`）输出 `ComplexityAssessment`，在内核规划阶段驱动 `build_plan_tiered` 四级阶梯（tier1 PlanMemory 质量加权匹配 → tier2 固定 DAG 模板 / tier3 Swarm 同级二选一、模板优先 → tier4 强制模板保底）；编译期 `LatencyEstimator` 预估耗时超过 SLA 阈值时自动降级到更简 complexity 模板（避坑），运行期 SLA 超时后降级为 L1 简化模板，复用已完成节点结果并标记 `degraded`。

## 双态编排：静态确定态 + 动态自主态

双态编排采用 **Workflow-Led 固定骨架 + 内核规划决策层** 的结构：外层是确定性的固定工作流骨架（`FlowDefinition`，静态确定态外壳），内核由 `build_plan_tiered` 四级阶梯决策——tier1 PlanMemory 缓存 / tier2 固定 DAG 模板命中时走零 Agent 调用的确定性路径（静态确定态），tier3 由 Swarm 多 Agent 自主规划兜底（动态自主态）。由 `FlowRunUseCase` 驱动骨架执行，在 `execute` 节点按 `source` 分流：`plan_memory` / `fixed_template` 委托 `execute_dag_with_replan`，`swarm_v20` 委托 `SwarmV20Agent`。

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ 双态编排（DualState Orch）：静态确定态 + 动态自主态                           │
│                                                                              │
│  外层：固定骨架 (Workflow-Led)                                               │
│  ┌────────────────────────────────────────────────────────────────────────┐  │
│  │                                                                        │  │
│  │  RunInputPayload ─► trigger ─► plan ─► security_gate ─► approval       │  │
│  │                                                                    │   │  │
│  │                                              ┌─ approved ─► execute ─┐  │  │
│  │                                              │                        │  │  │
│  │  sla_monitor (后台守护)                    └─ rejected/timeout ─┐    │  │  │
│  │                                                                 ▼    │  │  │
│  │                                                        closure ─► end │  │  │
│  │                                                                ▲     │  │  │
│  │                                                                └─────┘  │  │
│  │                                                                        │  │
│  │  节点失败 / SLA 超时 ────────────────────────► closure（强制跳转）      │  │
│  └────────────────────────────────────────────────────────────────────────┘  │
│                                                                              │
│       plan 节点 ──────► 生成内核 DagPlan                                      │
│       closure 节点 ◄──── 内核执行结束                                        │
│                                                                              │
│  ┌────────────────────────────────────────────────────────────────────────┐  │
│  │ 内核：动态 DagPlan                                                      │  │
│  │                                                                        │  │
│  │  ┌─ analyze: ComplexityEvaluator 评估复杂度 L1-L4 ─────────────────┐   │  │
│  │  │  输出 complexity_level → 作为后续规划与检索的过滤条件            │   │  │
│  │  └──────────────────────────────────────────────────────────────────┘   │  │
│  │                                                                        │  │
│  │  ┌─ plan: 四级阶梯规划 (build_plan_tiered 驱动) ────────────────────┐   │  │
│  │  │                                                                  │   │  │
│  │  │  ① tier1 PlanMemory 质量加权匹配 (命中即返回)                    │   │  │
│  │  │     ├─ 命中 → 复用 plan_json (source=plan_memory, 零 Agent)      │   │  │
│  │  │     └─ 未命中 ↓                                                  │   │  │
│  │  │  ② tier2 固定模板 / ③ tier3 Swarm 同级二选一, 模板优先            │   │  │
│  │  │     ├─ L1: [main] 单节点                                         │   │  │
│  │  │     ├─ L2: step1 → step2                                         │   │  │
│  │  │     ├─ L3: analyze → implement → integrate                      │   │  │
│  │  │     └─ L4: plan → analyze → impl_a ∥ impl_b → integrate         │   │  │
│  │  │  ④ tier4 保底 (仅 Swarm 不可用时强制模板)                        │   │  │
│  │  └──────────────────────────────────────────────────────────────────┘   │  │
│  │                                                                        │  │
│  │  执行 (Wave 级并行):                                                    │  │
│  │    DagPlan.nodes ─► topological_sort ─► waves ─► 逐 wave 并行执行      │  │
│  │                         │                                              │  │
│  │                         ▼ 节点失败                                     │  │
│  │                    LLM 重规划 (≤3 次) ─► 继续执行                      │  │
│  │                                                                        │  │
│  │  结束 ─► cognitive_orchestrator.consolidate_after_run 记忆固化         │  │
│  └────────────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 固定骨架（Workflow-Led）

主工作流骨架由 `MainWorkflowBuilder`（`domain/dynamic/services/main_workflow.py`）构建为 `FlowDefinition`，主链路为线性流程，approval 节点带条件分支，另有 `sla_monitor` 后台守护节点（`is_guardian=True`，不参与 edges）：

```
trigger → plan → security_gate → approval ──approved──→ execute → closure → end
                                            └─rejected|timeout─→ closure
```

| 节点 | 类型 | scope | 职责 |
|------|------|-------|------|
| `trigger` | START | outer | 四层安全门禁 `verify_four_layer_gate` + 启动 `SlaMonitor` |
| `plan` | PLAN | outer | 调用 `build_plan_tiered()` 生成内核 DagPlan（metadata: planner_mode=tiered） |
| `security_gate` | SECURITY_GATE | outer | 风险分级（LOW/MEDIUM/HIGH/CRITICAL），仅判风险不 interrupt |
| `approval` | APPROVAL | outer | 人工审批闭环（LOW/MEDIUM 自动通过，HIGH+ 阻塞 HITL） |
| `execute` | EXECUTE | outer | 委托 `execute_dag_with_replan` 执行内核 DagPlan |
| `sla_monitor` | SLA | outer | 后台守护节点，监控成本与延迟（monitor=cost_latency） |
| `closure` | CLOSURE | outer | 合规闭环（PII 脱敏 / 审计日志 / 停止 SLA / 合规校验） |
| `end` | END | outer | 输出 final_store |

骨架构建器：`engine/src/agentportcore/engine/domain/dynamic/services/main_workflow.py`

节点处理器：
- `security_gate_node` / `approval_node` / `closure_node` → `domain/dynamic/services/workflow_nodes.py`
- 骨架节点统一调度 → `application/use_cases/flow_run.py` 的 `FlowRunUseCase`

领域模型位于 `domain/entities/flow.py`：
- `FlowDefinition`：`flow_id` / `name` / `nodes` / `edges` / `start_node_id` / `end_node_id` / `version` / `metadata`
- `FlowNode`：`node_id` / `node_type` / `scope`（outer|kernel）/ `is_guardian` / `agent_slug` / `code_callable` / `condition_expr` / `parallel_node_ids` / `max_iterations` / `metadata`
- `FlowEdge`：`from_node` / `to_node` / `condition` / `fallback`
- `FlowNodeType`（14 种）：START / END / AGENT / CODE / CONDITION / PARALLEL / LOOP / PLAN / SECURITY_GATE / APPROVAL / EXECUTE / SLA / CLOSURE / SUBFLOW
- `FlowDefinition.validate()` 校验项：start/end 节点存在性、START 无入边/END 无出边、OUTER_ONLY 类型 scope 约束、guardian 不参与 edges、PARALLEL 引用存在性、拓扑环检测

`FlowRunUseCase.run_async()` 执行流程：
1. 初始化 `FlowRunState`（含 `variable_store` / `dag_plan` / `dag_results` / `gate_result` / `approval_result`）
2. 从 `start_node_id` 循环执行：`execute_node()` → `select_next_edges()` → 条件边解析（支持 `approved`/`rejected|timeout` 等状态匹配 + eval 表达式）
3. 并行分支汇合：多条出边同时命中时，并行执行并选取共同后继节点
4. fallback 回退：节点失败时沿 `FlowEdge.fallback` 跳转
5. SLA 超时 / 节点失败 → 强制跳转到 CLOSURE 节点
6. 结束 → `cognitive_orchestrator.consolidate_after_run` 记忆固化（组装 dag_run_result + conversation）

### 内核 DagPlan（动态规划）

内核 DagPlan 由 `build_plan_tiered()`（`application/use_cases/dag_plan.py`）四级阶梯生成：

| 优先级 | 来源 | 启用开关 | source 值 |
|--------|------|---------|-----------|
| tier1 | PlanMemory 质量加权匹配 | `plan_memory_match_enabled` | `plan_memory` |
| tier2 | 固定 DAG 模板（先考虑） | `fixed_template_enabled` | `fixed_template` |
| tier3 | Swarm 多 Agent 自主规划（与 tier2 同级二选一，模板优先） | `swarm_v20_mode` | `swarm_v20` |
| tier4 | 强制固定模板（仅 Swarm 不可用时保底） | — | `fixed_template`（带 warning） |

固定模板按复杂度生成拓扑（`build_plan_from_query`）：
- **L1**：`[main]` 单节点直跑
- **L2**：`step1 → step2(inherit_from=step1)`
- **L3**：`analyze → implement(ISOLATED if sub-agent, fork_context) → integrate`
- **L4**：`plan → analyze → implement_a ∥ implement_b → integrate`

DagPlan 执行由 `execute_dag_with_replan()`（`application/use_cases/dag_exec.py`）驱动：
- **Wave 级并行**：`topological_sort` 生成 waves，每 wave 内 `asyncio.gather` 并行，受 `dag_wave_concurrency` 信号量约束
- **节点输入聚合**：`depends_on` 输出作为 inputs，`inherit_from` 映射为 `inherit_{id}`，`fork_context=True` 注入 `_forked` 标记
- **Scope 隔离**：`scope='kernel'` 节点经 `ScopeGuard.filter_state_for_scope` 过滤状态
- **Subflow 嵌套**：`SubflowNode` 触发 `execute_subflow`，含循环检测（`validate_subflow_chain`）和深度限制
- **LLM 重规划**：节点失败触发 Replanner v2（S1-S4 策略）主路径，fallback 到 `handle_node_failure_with_replan`；重规划后经 ScopeGuard 三道校验（outer 不可变性 / scope 白名单 / 风险复审）；同一节点失败 ≥ 3 次振荡检测升级人工审批
- **Verify 节点**：`need_verify=True` 时追加验收节点

### 运行时动态 ExecutionMode 重分类

`DynamicExecutionModeClassifier`（`domain/dynamic/services/dynamic_execution_mode.py`）在节点执行前根据历史延迟、错误率、Blackboard 状态动态重分类 `ExecutionMode`（COLLABORATIVE / ISOLATED / HYBRID），支持 LLM 辅助决策（可关闭），每节点限频 3 次切换。

## 性能基准与规模实证（D5）

`engine/tests/unit/test_performance_benchmarks.py::TestDagScaleBenchmark` 对双态编排的**拓扑 wave 调度**（`dag_plan.topological_sort`）与**编译期校验**（`planning.preflight.preflight_dag_validate`）做 100 / 300 / 500 节点分层 DAG 基准，纯确定性、零 LLM、零外部依赖，可复现（`-s` 查看 `[scale]` 输出）：

| 节点数 | wave 数 | 最大 wave 宽度 | 拓扑调度 avg | 单节点均摊 | 编译期校验 avg |
|-------|--------|--------------|-------------|-----------|--------------|
| 100 | 10 | 10 | 0.051 ms | 0.51 µs | 0.66 ms¹ |
| 300 | 18 | 17 | 0.198 ms | 0.66 µs | 0.66 ms |
| 500 | 23 | 22 | 0.405 ms | 0.81 µs | 1.09 ms |

¹ 100 节点编译期校验首测 21.68 ms 为配置冷加载缓存所致，稳态（300 / 500 节点）均 < 1.1 ms。

**衰减曲线**：节点数 100→500（5×），拓扑调度延迟仅 0.051→0.405 ms（**7.53×**），呈近线性增长（断言 `< 10×`，排除二次方衰减）；单节点均摊 0.51→0.81 µs，最大并行 wave 宽度达 22。

> 注：本基准覆盖**调度 + 编译期校验**路径，全链路 500 节点 / 24h 长稳执行属 e2e 压测范畴，需在部署环境另行验证。

## 安全与多租户隔离

- **行级隔离（RLS）**：`alembic/versions/b2c3d4e5f6a7_v25_force_rls_unified_config.py` 对 `plan_memory_v20` / `plan_feedback_v20` / `skill_usage_v20` / `agent_template_v20` / `skills_config_v20` / `plan_memory_archive_v20` / `audit_log` / `task_progress` / `tool_result_index` 与 `unified_config` 共 10 张表启用并 `FORCE ROW LEVEL SECURITY`；`unified_config` 挂载 `tenant_isolation` 策略（`tenant_id = current_setting('app.tenant_id', true) OR tenant_id = 'global'`）。`infrastructure/postgres/connection.py` 在每条连接建立时自动 `SET app.tenant_id`（asyncpg / psycopg / 异步 psycopg 三条路径），确保 RLS 真正生效而非空策略。集成校验见 `tests/integration/test_rls_isolation.py`。
- **防篡改审计（哈希链）**：`infrastructure/audit/audit_logger.py` 为每条审计记录计算 `chain_hash = sha256(entry_fields + prev_hash)`，首条 `prev_hash = "genesis"`，形成可校验链式轨迹——任一中间记录被篡改都会导致后续哈希全部断裂。

## 认知记忆分层架构

AgentPortCore 采用 **六层认知记忆架构**，由 `CognitiveMemoryOrchestrator`（`agents/memory/orchestrator.py`）统一协调读写，按 Agent 角色差异化配置记忆策略。

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ 认知记忆分层架构                                                              │
│                                                                              │
│  CognitiveMemoryOrchestrator（统一协调层）                                    │
│    ├─ AGENT_MEMORY_POLICY（按角色差异化配置读写策略）                        │
│    │    ├─ planner     ├─ executor    ├─ coder    ├─ analyst    ├─ default   │
│    ├─ build_context()  ──► 按角色策略组装 WorkingMemory                      │
│    └─ active_search()  ──► HybridRetriever 跨层检索                          │
│                                                                              │
│  六层记忆（按持久性递减）                                                    │
│    ┌─ Core Memory ──────────────────────────────────────────────────────┐    │
│    │  职责：Agent 身份 / 偏好 / 长期目标                                  │    │
│    │  存储：semantic_store.py（core_priority 字段区分）                   │    │
│    └─────────────────────────────────────────────────────────────────────┘    │
│    ┌─ Semantic Memory ──────────────────────────────────────────────────┐    │
│    │  职责：事实知识 / 领域概念                                            │    │
│    │  存储：semantic_store.py（向量检索）                                 │    │
│    └─────────────────────────────────────────────────────────────────────┘    │
│    ┌─ Episodic Memory ──────────────────────────────────────────────────┐    │
│    │  职责：历史交互事件 / 决策上下文                                      │    │
│    │  存储：episodic_store.py                                            │    │
│    └─────────────────────────────────────────────────────────────────────┘    │
│    ┌─ Procedural Memory ────────────────────────────────────────────────┐    │
│    │  职责：操作模式 / 技能序列 / 成功策略                                 │    │
│    │  存储：procedural_store.py                                          │    │
│    └─────────────────────────────────────────────────────────────────────┘    │
│    ┌─ Session Memory ───────────────────────────────────────────────────┐    │
│    │  职责：当前会话短期上下文                                             │    │
│    │  存储：session_memory.py                                            │    │
│    └─────────────────────────────────────────────────────────────────────┘    │
│    ┌─ Working Memory ───────────────────────────────────────────────────┐    │
│    │  职责：单次推理临时上下文（token 预算裁剪）                           │    │
│    │  存储：working_memory.py                                            │    │
│    └─────────────────────────────────────────────────────────────────────┘    │
│                                                                              │
│  生命周期钩子                                                                 │
│    pre_run_boost(query)  ──►  Agent 运行  ──►  post_run_consolidation()      │
│    （检索注入+投毒过滤）          （推理/工具）       （蒸馏回写各层记忆）   │
│                                                                              │
│  质量与安全配套                                                               │
│    MemoryDistiller        蒸馏摘要                                            │
│    MemoryDedupService     语义去重                                            │
│    MemoryQualityService   质量评分 / 衰减                                     │
│    MemoryCritic           写入审查                                            │
│    PoisoningGuard         投毒检测                                            │
│    MemoryAuditService     审计日志                                            │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 六层记忆

| 层级 | 类型 | 职责 | 存储 |
|------|------|------|------|
| **Core Memory** | 核心身份 | Agent 身份、偏好、长期目标 | `semantic_store.py`（`core_priority` 字段） |
| **Semantic Memory** | 语义事实 | 事实知识、领域概念（向量检索） | `semantic_store.py` |
| **Episodic Memory** | 情景事件 | 历史交互事件、决策上下文 | `episodic_store.py` |
| **Procedural Memory** | 程序技能 | 操作模式、技能序列、成功策略 | `procedural_store.py` |
| **Session Memory** | 会话上下文 | 当前会话的短期上下文 | `session_memory.py` |
| **Working Memory** | 推理黑板 | 单次推理的临时上下文（token 预算裁剪） | `working_memory.py` |

### 生命周期钩子

```python
# 运行前：预检索相关记忆注入上下文
pre_run_boost(query, uid) → {chunks, sources}

# 运行后：蒸馏运行结果回写各层记忆
post_run_consolidation(run_id, run_output, run_context)
```

记忆系统经 Port 协议解耦：契约定义于 `domain/ports/memory_orchestration.py`（`MemoryOrchestrationPort`），默认实现为 `agents/memory/port_adapter.py`，经 `application/deps.py` 注入为 `deps.memory_orchestration`。Application / Infrastructure 层一律通过该端口访问（`pre_run_boost` / `post_run_consolidation` / `build_context` / `consolidate_after_run` / `store_memory` 等），不直接依赖 `agents.memory` 实现；旧 `use_cases/memory_service.py` 门面已删除。

### 角色差异化策略

`AGENT_MEMORY_POLICY` 按 Agent 角色配置各层记忆的读写开关、检索优先级、token 预算：

| 角色 | semantic | episodic | procedural | working 预算 |
|------|----------|----------|------------|-------------|
| `planner` | ✅ 高优 | ✅ | ✅ | 高 |
| `executor` | ✅ | ✅ | ✅ 高优 | 高 |
| `coder` | ✅ | ✅ | ✅ 高优 | 高 |
| `analyst` | ✅ 高优 | ✅ | ✅ | 中 |
| `default` | ✅ | ✅ | ✅ | 中 |

### 质量与安全配套

| 服务 | 职责 |
|------|------|
| `MemoryDistiller` | 运行后蒸馏，生成摘要条目回写 semantic/procedural |
| `MemoryDedupService` | 语义去重，避免记忆冗余 |
| `MemoryQualityService` | 记忆质量评分与衰减 |
| `MemoryCritic` | 记忆写入前的内容审查 |
| `PoisoningGuard` | 检索内容的投毒风险检测（`check_poisoning_risk`） |
| `MemoryAuditService` | 记忆操作审计日志 |
| `WorkingMemoryCheckpointService` | Working Memory 断点恢复 |

### Memory Tools

Agent 可通过工具直接操作记忆：`MemorySearchTool` / `MemoryUpdateTool` / `MemoryDiffTool` / `MemoryTimeTravelTool`，由 `get_memory_tools()` 统一注册。

## 输入输出结构化契约

重构后所有跨边界数据均通过强类型模型传递，替代松散 `dict[str, Any]`。

### 输入：RunInputPayload

`domain/entities/run_input.py` 定义统一输入负载（Pydantic BaseModel）：

```python
class RunInputPayload(BaseModel):
    message: str = ""                         # 用户原始消息
    agent_context: dict[str, Any] = {}        # Agent 上下文（角色、能力等）
    content_blocks: list[dict[str, Any]] = [] # 多模态内容块（dict 形式）
    multimodal_summary: str = ""              # 多模态摘要（供 LLM 快速理解）
```

`Run` 实体的 `input_payload` 字段存储原始 dict，通过 `Run.parsed_input` 属性解析为 `RunInputPayload`。

### 内容块：ContentBlock

`domain/entities/content_block.py` 定义多模态内容块：

```python
@dataclass
class ContentBlock:
    type: str                          # text / image / audio / video / file
    storage_url: str | None = None     # 对象存储 URL
    mime: str | None = None            # MIME 类型
    text: str | None = None            # 文本内容
    metadata: dict | None = None       # 元数据
```

### 规划：TaskSpec / TaskPlan

`planning/models.py` 定义强类型规划模型（Pydantic BaseModel，内置校验）：

```python
class TaskSpec(BaseModel):
    task_id: str                       # t1/t2/... (顶层) 或 a1/a2/... (并行分支)
    description: str                   # 可执行子任务描述
    agent_slug: str                    # 分配的 agent slug
    depends_on: list[str] = []         # 依赖的 task_ids
    can_parallel: bool = True          # 是否可与无依赖任务并行
    expected_output: str | None = None # 期望产出说明
    tool: str | None = None            # 调用的工具名
    tool_args: dict[str, Any] | None = None

class TaskPlan(BaseModel):
    tasks: list[TaskSpec]              # 子任务列表（1-20 个）
    synthesis_task_id: str             # 综合/最终任务的 task_id
    reasoning: str                     # 规划逻辑说明
    # 内置校验: unique_task_ids / depends_on_refs_exist / no_cyclic_dependency
```

### 输出

Run 实体输出字段：
- `output_preview: str` — 最终输出预览
- `execution_history: list[dict]` — 执行历史（含 attempt_no / latency / status）
- `manifest: dict` — 运行清单（含 content_blocks 等结构化输出）

## Swarm V20 — 双态编排的动态自主态执行组件

SwarmV20Agent 是**双态编排的动态自主态执行组件**（tier3：当 tier2 固定模板不适用时，由 `build_plan_tiered` dispatch 委托执行），不再作为独立编排架构存在；外层 Workflow-Led 外壳（security_gate / approval / quality_gate / closure）对其统一收口。核心设计是"配置即路由"：路由决策完全由 PostgreSQL 中的配置表驱动。

### 启用方式

```bash
export AGENTPORTCORE_SWARM_V20_MODE=on   # on（默认）/ canary / shadow / off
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

### 热重载管道（PG LISTEN/NOTIFY）

```
PUT /v1/parallel-groups/{id}
  → db.write_session() 更新 PG 表
  → trigger_pg_notify() 发送 NOTIFY swarm_v20_config_changed
  → 所有 worker 的 config_hotloader LISTEN 到
  → 30s TTL 缓存失效 → 下一次 run 自动生效（无需重启）
```

### 路由模式与灰度

`swarm_v20_mode` 支持四种灰度模式（默认 `on`）：

| 模式 | 行为 | 适用场景 |
|------|------|----------|
| `on` | 100% 请求走 SwarmV20Agent | 全量生产（默认值） |
| `canary` | 按 `thread_id hash % 100 < canary_percent` 百分比分流 | 渐进式放量 |
| `shadow` | 主路径走旧架构 + 后台 asyncio 异步跑 swarm_v20 做双轨 diff | 预发验证 |
| `off` | 完全走旧 MetaAgentRouterV2 单 Agent | 极特殊回滚 |

### 状态查询 API

`/v1/swarm/status`、`/v1/swarm/agents`、`/v1/swarm/federation`、`/v1/swarm/canary`、`/v1/swarm/checkpoints` — 供前端 SwarmMonitor 面板使用。

## 开放协议生态（Layer 3 protocol/）

AgentPortCore 遵循 Linux Foundation **AAIF**（Agent AI Foundation）治理框架，以三层协议模型对外暴露能力。**所有协议默认启用**，通过 `.env` 开关控制：

```
┌─────────────────────────────────────────────────────┐
│  AG-UI   Agent ↔ User    人机交互事件流（SSE）      │
│  A2A     Agent ↔ Agent   多 Agent 协调 Task 协议    │
│  MCP     Agent ↔ Tool    工具/数据暴露（3 种传输）  │
└─────────────────────────────────────────────────────┘
   内部统一：LangGraph StateGraph + Asyncio 调度 + PG
```

### MCP (Model Context Protocol)

| 维度 | 实现 |
|------|------|
| 暴露能力 | `tools`（可执行函数，Agent 也可作为 tool 暴露）· `resources`（知识库/图谱/运行状态）· `prompts`（预定义提示模板 JSON Schema） |
| 传输层 | **Streamable HTTP**（默认，支持 LB round-robin）· SSE Server-Sent Events · stdio（本地嵌入式） |
| AAIF 合规 | 工具权限审计 · JSON Schema 参数校验 · 租户隔离 · 速率限制 |
| 配置开关 | `MCP_ENABLED=true`（默认） / `MCP_SERVER_TRANSPORT=streamable_http` / `MCP_AGENT_ADDRESSING_ENABLED=true` |
| 代码入口 | `protocol/mcp_server.py` · `protocol/mcp_stdio.py` · `interfaces/mcp_client.py` |
| 内置多模态工具 | `agentportcore_multimodal_ocr` / `vision_analyze` / `table_extract` / `generate_image` / `transcribe` |
| 外置 MCP 服务 | `mcp_ecosystem/` — 独立多模态 MCP Server，启动：`make mcp-server-start`（stdio）或 `make mcp-server-start-http`（HTTP :8765） |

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
| 标准事件映射 | 12 种内部事件 → AG-UI 标准事件（见 `protocol/ag_ui.py` 映射表） |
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

## 评测集体系 (eval/)

AgentPortCore 采用 **三层评测集体系**，与领域内评估引擎 `evaluation_framework.EvaluationLevel` 对齐，全部样本共用统一 JSONL Schema，由 `eval/runner.py` 调度打分并聚合产出报告。核心目标：**默认模式（零外部依赖、零 LLM）下全绿可复现**，作为 PR 合并与周度发布的质量门禁。

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ 评测集体系 (eval/)                                                            │
│                                                                              │
│  三层结构（聚合权重 L1×0.3 + L2×0.4 + L3×0.3，对齐 eval_engine 默认权重）    │
│  ┌─ L1 确定性评测集 ──────────────────────────────────────────────────────┐  │
│  │  零 LLM · 零外部依赖 · 固定输入可复现（方差=0） · 单次 ≤ 60s           │  │
│  │  ① 黄金轨迹差分  ② 测试存在性  ③ 协议契约自洽                          │  │
│  └────────────────────────────────────────────────────────────────────────┘  │
│  ┌─ L2 LLM-Judge 评测集 ─────────────────────────────────────────────────┐  │
│  │  委托 eval_engine.evaluate_run；无 LLM gateway 时走 L1 规则兜底 SKIP  │  │
│  │  生产回放 + 对抗扩增 + 记忆语料；真实样本占比 ≥ 60%                     │  │
│  └────────────────────────────────────────────────────────────────────────┘  │
│  ┌─ L3 人工评审评测集 ───────────────────────────────────────────────────┐  │
│  │  Golden 预置期望分（双人交叉评审 κ ≥ 0.7） + 故障注入确定性判定        │  │
│  └────────────────────────────────────────────────────────────────────────┘  │
│                                                                              │
│  项目评估指标（十大维度，权重驱动）：complex_problem / dynamic_replan / ... │
│  终态验收：数量下限 · 维度覆盖 ≥ 0.95 · L1 复现 · 默认全绿 · L2 真实占比    │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 三层评测集

| 层级 | 名称 | 判定方式 | 聚合权重 | 外部依赖 | 启用开关 |
|------|------|---------|---------|---------|---------|
| **L1** | 确定性评测集 | 黄金轨迹差分 / 测试存在性 / 协议契约 | 0.3 | 无 | 默认全量 |
| **L2** | LLM-Judge 评测集 | 委托 eval_engine（无 gateway 走 L1 规则兜底） | 0.4 | 可选 LLM gateway | `EVAL_USE_LLM=1` 启用真实 Judge |
| **L3** | 人工评审评测集 | Golden 预置期望分 + 故障注入确定性判定 | 0.3 | 无 | 默认全量 |

当前样本规模（`eval/reports/latest.json`）：**L1 1854 / L2 585 / L3 65**，`total_score=0.957`，`overall_pass=true`。

### 统一样本 Schema

所有样本共用 `eval/datasets/schema.py` 的 `EvalSample`，JSONL 一行一样本，保证加载器 / 运行器 / 差分引擎无差别处理：

```python
@dataclass
class EvalSample:
    sample_id: str          # 唯一标识
    level: str              # l1 / l2 / l3
    tags: list[str]         # 来源(source:*) / 套件(suite:*) / 复杂度(complexity:L*) / 维度(dimension:*)
    query: str = ""         # 用户输入 / 测试定位
    input_payload: dict     # 运行入参
    expected: dict          # 期望输出 / trace_id / test_path / fault_type / reviewers ...
    criteria: list[str]     # 验收准则标签
    threshold: float = 0.7  # 通过阈值
    metadata: dict          # 元数据（created_at / source 等）
```

标签约定：
- `source:*` — 来源：`trace` / `from_tests` / `protocol_contract` / `production` / `memory` / `adversarial` / `golden` / `fault_injection`
- `suite:*` — 套件：`regression` / `llm_judge` / `golden` / `fault_injection`
- `complexity:L1`~`L4` — 复杂度等级（映射 `ComplexityLevel`）
- `dimension:<slug>` — 项目评估维度（见下）

### 数据集目录

```
eval/
├── datasets/
│   ├── l1/                          # 确定性评测集（1854 样本）
│   │   ├── traces/                  #   24 个黄金轨迹 JSON（build_plan_from_query 产物）
│   │   ├── from_traces/traces.jsonl #   24   轨迹差分样本（source:trace）
│   │   ├── from_tests/tests.jsonl   #   1794 测试存在性样本（source:from_tests）
│   │   └── protocol/                #   36   协议契约样本（mcp/a2a/ag_ui 各 12）
│   ├── l2/                          # LLM-Judge 评测集（585 样本）
│   │   ├── production/production.jsonl          # 245 生产回放（含 7 条 dualstate 双态专项）
│   │   ├── memory/memory.jsonl                  # 120 记忆语料
│   │   └── adversarial/                         # 220 对抗样本（115 原始 + 105 扩增）
│   └── l3/                          # 人工评审评测集（65 样本）
│       ├── golden/golden.jsonl                 # 30 Golden 场景（含双人评审）
│       └── fault_injection/faults.jsonl        # 35 故障注入（含 7 条双态专项）
├── reports/                       # 评测报告（latest.json / verify.json / distribution_*.json）
├── scripts/                       # 数据生成 / 校验 / 漂移监控
├── schema.py loader.py            # 统一样本与加载器（递归扫描 *.jsonl）
├── dimensions.py                  # 项目评估指标（唯一事实来源）/ 权重 / 归一化
├── runner.py                      # 调度三层评测 + 聚合得分 + 产出报告
├── diff_engine.py                 # L1 黄金轨迹差分（纯确定性）
├── fault_injector.py              # L3 故障注入判定
└── agreement.py                   # L3 标注者间一致性（Cohen's κ）
```

### 项目评估指标（十大维度）

`eval/dimensions.py` 是项目评估指标的**唯一事实来源（single source of truth）**，独立定义十大维度及其权重，不依赖任何外部规则文件。样本 `dimension:<slug>` 标签、runner 维度覆盖统计、报告加权聚合全部基于本模块，避免口径不一致。

| slug | 名称 | 权重 |
|------|------|------|
| `complex_problem` | 复杂问题处理能力 | 0.24 |
| `dynamic_replan` | 动态适应性与重规划能力 | 0.16 |
| `collaboration` | Agent 协同与冲突消解能力 | 0.12 |
| `security` | 安全性 | 0.12 |
| `scale` | 支持项目规模 | 0.10 |
| `token_cost` | Token 消耗成本 | 0.08 |
| `extensibility` | 可扩展性 | 0.06 |
| `production_readiness` | 生产就绪度 | 0.05 |
| `simplicity` | 架构简洁性 | 0.04 |
| `official_stack` | 官方技术栈利用 | 0.03 |

兼容历史别名 slug（`executable`/`verify`/`context_handling` → `complex_problem` 等），旧样本仍可被统计识别。维度覆盖要求：跨三层全部样本，每维度 ≥ 5 条，覆盖率 ≥ 0.95。

### L1 黄金轨迹差分引擎

`eval/diff_engine.py` 将 `build_plan_from_query` 产出的确定性 `DagPlan` 序列化为黄金轨迹（`eval/datasets/l1/traces/*.json`，24 条覆盖 L1-L4），评测时对同一 query 重新生成计划并做结构化差分：

| 差分指标 | 说明 | 评分占比 | 通过条件 |
|---------|------|---------|---------|
| `node_coverage` | 新轨迹节点对黄金节点的覆盖率 | 0.50 | ≥ 0.9 |
| `wave_count_diff` | 波次数偏差 | 0.25 | = 0 |
| `node_count_diff` | 节点数偏差 | 0.25 | = 0 |

纯确定性计算，零 LLM 调用，固定输入下结果完全可复现。可选 `EVAL_USE_HARNESS=1` 对接 `PlanBenchmarkHarness`，失败回退自构造 `PlanBenchmarkReport`。

L1 另外两类样本：
- **测试存在性**（`source:from_tests`）：`TestPresenceChecker` 用 AST 预扫描 `tests/` 与 `engine/tests/`，校验 `test_path::test_func` 存在，阈值 1.0。
- **协议契约**（`source:protocol_contract`）：校验 `expected.required_response_fields` 非空且 `expected_status` 存在，阈值 1.0。

### L2 LLM-Judge 评测

`run_l2` 委托 `eval_engine.evaluate_run`，按样本 `complexity:*` 标签传入复杂度。两种模式：
- **默认模式**（无 LLM gateway）：走 `engine._l1_rule_based` 规则兜底，`judge_mode=skipped_no_gateway`，保证 CI 零外部依赖全绿。
- **真实 Judge**（`EVAL_USE_LLM=1`）：调用真实 LLM Judge，聚合 `engine.get_aggregate_score`。

L2 真实样本占比（`source:production` + `source:memory`）要求 ≥ 60%，防止纯对抗合成样本稀释真实性。

### 14 维官方框架评测（Phase 2）

评测内核已独立为 `agentportcore.evaluation` 包，定义 14 个对齐 2026 主流红队/评测标准的逐样本评分维度（维度定义、严重度 A-D 分级映射、报告结构、一致性度量均以该包为单一事实来源）。`EVAL_USE_LLM=1` 且配置可用 LLM 端点时，runner 会在报告 `dimensions` 字段增量产出各维度归一化评分（0-1）；默认关闭时 `dimensions` 为空，三层基线分数与行为完全不变（零回归、零外部依赖）。

| 维度 slug | 实现来源 | 接入状态 |
|-----------|---------|---------|
| `task_completion` / `tool_calling` / `orchestration_correctness` / `dynamic_replan` / `instruction_following` / `memory_consistency` | Langfuse LLM-as-a-Judge（rubric 内联，离线由 `scorers.llm_judge` 同口径兜底） | 已接线（`EVAL_USE_LLM=1` 时按样本上限运行） |
| `safety` | **PyRIT** `SelfAskGeneralTrueFalseScorer` 专项判定，不可用时降级到同口径 LLM-judge | 已接线，输出 A-D 严重度分级 |
| `rag_quality` | **Ragas** Faithfulness / AnswerRelevancy / ContextPrecision / ContextRecall 加权均值，不可用时降级到同口径 LLM-judge | 已接线（`evaluation[all]` 安装 ragas/pyrit 后启用专项实现） |
| `tenant_isolation` / `access_control` | opa-py-wasm 薄适配 | 待 SUT 侧产出策略判定原始结果 |
| `auditability` / `reliability` / `latency` | OTel / 混沌 / locust 薄适配 | 待 SUT 侧产出遥测原始结果 |
| `token_cost` | OTel 数值度量 | 待 SUT 侧产出遥测原始结果 |

LLM 端点配置复用项目既有 `OPENAI_*` 约定，支持 `EVAL_LLM_*` 显式覆盖；维度评分样本上限由 `EVAL_DIM_SAMPLE_LIMIT`（默认 20）控制。专项 scorer（pyrit / ragas）在 `EVAL_USE_LLM=1` 且依赖可用时优先于通用 LLM-judge 注册（同一 slug 只保留一个实现，择优替换、不并存）；专项依赖不可用时自动回退到同 slug 的 LLM-judge，绝不阻断主流程。adapter 维度所需的 SUT 原始结果经 `adapter_raw` 注入，由薄适配层统一归一化为 A-D 分级。

### Langfuse 生产闭环（HITL 标注 + 漂移检测）

Langfuse v4 作为评测与可观测主平台，通过 `docker-compose.yml` 提供 self-hosted 一键部署（`langfuse/langfuse:4.88` Web `:3001` + `langfuse-worker:4.88` + ClickHouse `:8123`，**Postgres 复用主库实例（5432）的独立 `langfuse` database，与 `agentportcore` 库物理隔离**，复用现有 Redis，端口避开主服务 `3000`/`9000`）。密钥类变量见 `.env.example`（`LANGFUSE_POSTGRES_PASSWORD` / `LANGFUSE_CLICKHOUSE_PASSWORD` / `LANGFUSE_NEXTAUTH_SECRET` / `LANGFUSE_SALT` / `LANGFUSE_ENCRYPTION_KEY`），SDK 默认 base URL 指向 `http://localhost:3001`。

单节点 self-hosted 部署要点（均已在 `docker-compose.yml` 预置，开箱即用，无需额外配置）：

- **Postgres 复用主库实例**：Langfuse 不单独起 PG，数据落在主库（5432）的独立 `langfuse` database，与主业务 `agentportcore` database 物理隔离、零表名/schema 冲突；主库 `template1` 已预装 postgis/pg_stat_statements/pg_search/vector 等扩展，新建 `langfuse` 库自动继承等价运行环境。`langfuse` database 与 role 由 `scripts/init-postgres.sql` 幂等创建（删卷干净重建时自动生成），Web/Worker 的 `DATABASE_URL` 指向 `postgres:5432/langfuse`。
- `CLICKHOUSE_CLUSTER_ENABLED=false`：单节点 ClickHouse 建表用 `MergeTree`，不依赖 ZooKeeper；若缺省为 `true` 会生成 `ReplicatedMergeTree` DDL，单节点无 ZooKeeper 时迁移失败。
- `CLICKHOUSE_MIGRATION_URL=clickhouse://langfuse-clickhouse:9000`：迁移工具走 native 协议（9000），不可用 HTTP（8123），否则报 `unknown driver http`。
- `REDIS_CONNECTION_STRING=redis://redis:6379`：v4 worker 的队列（BullMQ）读取此变量（而非 `REDIS_URL`），缺失时 worker 回退连 `localhost:6379` 失败并拒绝启动。
- `LANGFUSE_S3_EVENT_UPLOAD_*`：v4 强制要求事件上传的 S3 兼容存储，本项目复用现有 `dev-minio`（`http://dev-minio:9000`，bucket `langfuse`，凭证 `agentportcore`/`agentportcore`），无需单独部署 minio；首次启动前需在 minio 中创建 `langfuse` bucket。
- ClickHouse 健康检查用容器自带 `clickhouse-client`（镜像不含 `curl`）；Web 健康检查用 `node` 内连容器 hostname（镜像不含 `curl`/`wget`，且服务绑定容器 IP 而非 `localhost`）。

runner 全量运行时接入两个生产闭环（均 best-effort，未配置 Langfuse 时静默跳过，绝不阻断三层评测）：

- **HITL 人工标注**：`collect_dimension_scores` 对每条 L2 样本计算维度均值，低于 `EVAL_HITL_ENQUEUE_THRESHOLD`（默认 0.6）的样本自动推入 Langfuse annotation queue `agentportcore-human-review`（绑定 `human_overall` 分数字段），在 Langfuse UI 可见可评审；入队上限由 `EVAL_HITL_ENQUEUE_MAX`（默认 50）控制。已完成标注的分数可通过 `langfuse_client.fetch_completed_annotations(queue_id)` 回收。
- **漂移检测**：`run_drift_check` 对每个 LLM-judge 维度，从 Langfuse 拉取近 24h（recent）与前 24h（prior）的数值分数，以 prior 的 (mean, std) 为 baseline，用 z-score 判定漂移（`|z| ≥ 2.0` 且双边样本均 ≥ 5），检测结果随报告打印；`baseline_std=0` 时退化为绝对偏移判定。纯算法实现位于 `agentportcore.evaluation.drift`，零外部依赖、离线可测。

```bash
# 启动 self-hosted Langfuse
docker compose up -d langfuse-clickhouse langfuse-web langfuse-worker
# 全量评测：低分样本自动入队人工标注 + 漂移检测输出（未配置 Langfuse 时两项静默跳过）
make eval-all
```

### 版本回归对比守门（Phase 3）

模型切换 / Prompt 变更 / 版本迭代时，对比候选评测报告与基线快照，裁决候选版本是否相对基线退化，对齐实施方案 §5.3 / §6 Phase 3：

- **离线报告并排对比**（`eval/scripts/regression_gate.py`）：纯函数实现，零 LLM 依赖，默认仅输出参考结论、不阻塞门禁；显式 `--block` 时存在退化则退出码非 0，可接入 CI。该模式对齐 §7 风险 #1 回退约定——不替代官方 `ArenaGEval` pairwise 裁决（后者需在线 LLM，由 `EVAL_USE_LLM=1` 启用）。
- **基线快照存档**：runner 全量运行（`--level all`）时，除 `eval/reports/latest.json` 外，额外将报告存档为 `eval/reports/snapshots/report-<时间戳>.json`，作为回归对比的 baseline 来源；单 level 运行不存档，避免非全量报告污染基线。

```bash
# 对比最新快照（baseline）与 latest.json（candidate），仅参考
uv run python eval/scripts/regression_gate.py
# 指定报告 + 阈值 + 阻塞模式（退化时退出码 1）
uv run python eval/scripts/regression_gate.py --baseline <path> --candidate <path> \
    --block --total-threshold 0.02 --dim-threshold 0.05
```

判定口径：`candidate.total - baseline.total < -total_threshold`、baseline pass → candidate fail、任一维度归一化分降幅超 `dim_threshold`，任一命中即记入 `reasons`。维度级对比复用 `evaluation.metrics.arena.compare_versions`，缺 `dimensions` 数据（默认无 LLM）时优雅降级为总分 / 层级对比。

### L3 人工评审与故障注入

- **Golden 场景**（`suite:golden`）：样本 `expected.reviewers` 携带两位标注者独立评分，`eval_engine.submit_l3_human_review` 提交人工评审；`expected_score` 作为预置期望分。
- **故障注入**（`suite:fault_injection`）：`fault_injector.py` 校验 `fault_type` 受支持且 `expected_recovery` 命中该故障类型的标准恢复关键词，即视为场景定义有效。支持 10 类故障：`timeout` / `crash` / `network_partition` / `infinite_loop` / `malformed_output` / `state_loss` / `rate_limit` / `dependency_failure`，以及双态编排专项的 `tier_degrade`（四级阶梯降级链断裂）与 `oscillation`（重规划震荡检测与抑制）。真正的运行时故障注入（挂起/断网）属 e2e 范畴，不在评测集层执行。
- **标注者一致性**（`agreement.py`）：对 Golden 样本计算 Cohen's κ（passed 二元标签 + 质量分桶 good/fair/poor），要求 κ ≥ 0.7。

### 双态编排（DualState Orch）评测覆盖

编排架构重构为双态后，评测体系**不重建、不重构**，仅针对双态引入的新行为做增量覆盖，保证默认模式（零 LLM / 零外部依赖）仍全绿：

- **四级阶梯切换**（`build_plan_tiered` 按需切换）：L3 新增 `tier_degrade` 故障（fault-029~032），覆盖 tier1 PlanMemory 缓存命中但质量不足降级 tier2 模板、tier2 模板不适用降级 tier3 Swarm、tier3 不可用降级 tier4 保底、SLA 编译期预估超限自动降级；L2 新增 7 条 `dualstate-` 生产回放样本覆盖缓存复用、模板判定、Swarm 切换、并行 wave 等路径。
- **SLA 自动降级**：通过 `tier_degrade` fault-032 与 `dualstate-003` 样本覆盖 `LatencyEstimator` 超阈值后的模板降级与 `degraded` 节点标记。
- **重规划震荡检测与抑制**：L3 新增 `oscillation` 故障（fault-033~035），覆盖单节点 `replan_count ≥ 3` 震荡检测、持续震荡升级人工审批（HITL）、circuit 抑制重规划避免死循环。

这些增量样本均通过 `expected_recovery` 命中 `SUPPORTED_FAULTS` 关键词实现确定性判定，不引入任何运行时执行或外部依赖。

### 数据生成与增量

`eval/scripts/` 提供数据生成与维护工具，全部幂等可重入：

| 脚本 | 职责 |
|------|------|
| `gen_golden_traces.py` | 由 `build_plan_from_query` 生成 L1 黄金轨迹 |
| `convert_tests_to_eval.py` | 扫描测试用例生成 L1 测试存在性样本 |
| `gen_protocol_contracts.py` | 生成 L1 协议契约样本（MCP/A2A/AG-UI） |
| `extract_production_samples.py` | 从生产日志抽取 L2 生产回放样本 |
| `extract_memory_corpus.py` | 抽取 L2 记忆语料样本 |
| `gen_l2_samples.py` / `adversarial_augment.py` | 生成 L2 对抗样本并扩增 |
| `gen_l3_samples.py` | 生成 L3 Golden 与故障注入样本 |
| `increment_l2.py` | **L2 每周增量**：按 ISO 周确定性新增（≥ 50/周），幂等 |
| `drift_monitor.py` | 监控 L2 数据集分布漂移（仅告警，非阻塞） |
| `verify_dataset.py` | 终态验收校验（CI 门禁） |
| `regression_gate.py` | 版本回归对比守门（候选报告 vs 基线快照，默认参考不阻塞，`--block` 可接 CI） |

周度增量通过 GitHub Actions 自动提交回仓库（`eval: weekly L2 increment (auto)`），保证评测集持续生长。

### 终态验收校验

`make eval-check`（`eval/scripts/verify_dataset.py`）执行终态验收，退出码 0 为全部通过：

| # | 校验项 | 阈值 |
|---|--------|------|
| 1 | 样本数量下限 | L1 ≥ 90 · L2 ≥ 400 · L3 ≥ 58 |
| 2 | 项目评估维度覆盖 | 十大维度每维度 ≥ 5 条，覆盖率 ≥ 0.95 |
| 3 | L1 可复现 | 固定输入连续两次运行，得分与通过计数方差 = 0 |
| 4 | L1 性能 | 单次运行 ≤ 60s |
| 5 | 默认模式全绿 | `overall_pass=True` 且 `total_score ≥ 0.7` |
| 6 | L2 真实占比 | production + memory 占比 ≥ 0.60 |
| 7 | L3 标注一致性 | Golden 样本 Cohen's κ(passed) ≥ 0.7 |

报告写入 `eval/reports/verify.json`。

### CI 门禁

`.github/workflows/eval.yml` 调度三层评测：

| Job | 触发时机 | 内容 | 阻塞性 |
|-----|---------|------|--------|
| `eval-l1-gate` | PR（main/develop）+ 手动 | 跑 L1 + 数据集健康校验 | **PR 必过** |
| `eval-l2-nightly` | 每天 UTC 02:00 | 跑 L2（默认模式）→ 容量冒烟门禁（SUT 不可达优雅跳过，非阻塞） | 非阻塞 |
| `eval-full` | 每周日 UTC 20:00 + 手动 | L2 周增量生成 → 漂移监控 → 三层全量聚合 → 版本回归对比（vs 上周 run，非阻塞参考）→ 容量门禁（weekly load，非阻塞） | 报告归档 |

`concurrency` 按 ref 分组并取消进行中的运行，避免重复评测。

### Makefile 命令

```bash
make eval-l1          # L1 确定性评测（PR 必过关卡，<=60s）
make eval-l2          # L2 LLM-Judge（默认兜底；EVAL_USE_LLM=1 启用真实 Judge）
make eval-l3          # L3 人工评审（Golden 预置分 + 故障注入判定）
make eval-all         # 三层全量评测，输出聚合报告（默认零外部依赖全绿）
make eval-check       # 终态验收校验（数量/覆盖/复现/全绿/真实占比/一致性）
make eval-increment   # L2 每周增量样本生成（幂等可重入）
make eval-regression  # 版本回归对比守门（最新快照 vs latest，仅参考；--block 需直接调脚本）
make eval-capacity    # locust 容量压测门禁（SUT 不可达优雅跳过；EVAL_CAPACITY_TARGET 指定目标；--block 需直接调脚本）

EVAL_USE_LLM=1 make eval-l2          # 启用真实 LLM Judge
EVAL_USE_HARNESS=1 make eval-l1       # 对接 PlanBenchmarkHarness
```

## 快速启动

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
uv sync --all-extras
cd frontend && pnpm install && cd ..
docker compose up -d

# 架构铁律检查
uv run python -m agentportcore.engine.architecture_boundary_checker .

# 全量测试
uv run pytest tests/ -q
```

## 服务启动方式

项目可独立启动的服务如下（authz-service 为可选独立授权服务，默认不启用）：

| 服务 | 模块路径 | 端口 | 说明 |
|------|---------|------|------|
| Engine API | `agentportcore.engine.server.main:app` | 5050 | 主 API 网关（内嵌 Worker 能力，单进程可覆盖后端全部） |
| Engine Worker | `agentportcore.engine.worker.main:app` | 5051 | 独立后台 Worker（分布式部署时单独启动） |
| Product A | `agentportcore.apps.product_a.server.main:app` | 5060 | Layer4 产品 BFF |
| Frontend Gateway | `pnpm dev:gateway` | 5180 | 前端 Vite dev gateway |
| authz-service | `python -m authz_service.main` | 5052 | 独立授权服务（SpiceDB + OPA，权限系统重构阶段二；仅 `permission_adapter_impl=authz_service` 时需要，默认 postgres 模式不启动） |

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
make test            # 全量 pytest
make lint            # ruff 检查
```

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
| **auth** | `/v1/auth` | 登录 / 注册 / 验证码 / JWT 刷新 / MFA / SSO / Passkey | 用户认证（argon2 + JWT + TOTP MFA + OIDC SSO + WebAuthn Passkey） |
| **core** | `/v1/agents` `/v1/runs` `/v1/threads` | 注册表、Run CRUD、Thread、消息 | Agent 注册 → 调度执行 → 会话消息全链路 |
| **orchestrator** | `/v1/orchestrator` | `POST /run` · `GET /info` · `POST /assess-complexity` | 双态编排 L1-L4 入口（SSE 流） |
| **agent_config** | `/v1/agent-configs` | CRUD + `list-visible` (ACL) + `resolve-context` + `set-default` | Agent 配置实例级管理，ShareScope 四种可见性 |
| **tools** | `/v1/tools` `/v1/toolboxes` `/v1/graph` | 工具注册、Toolbox 版本管理、知识图谱 | 工具与图谱 |
| **knowledge** | `/v1/kbs` `/v1/search` | KB CRUD、文件上传、chunk 操作、向量搜索、图谱 | ParadeDB + pgvector 持久化 |
| **multimodal** | `/v1/multimodal` | OCR / Vision / Image Gen / Transcribe | 多模态能力 |
| **flows** | `/v1/flows` `/v1/collaborations` `/v1/checkpoints` | Flow CRUD + 运行、Collaboration 状态机、Checkpoint | LangGraph DAG 执行、多 Agent 平级协作、线程持久化 |
| **platform** | `/v1/scheduler` `/v1/admin` `/v1/security` `/v1/governance` | 调度器 stats、管理员快照、四层安全门控、治理评估 | 运维/安全视角 |
| **observability** | `/v1/otel` `/v1/metrics` `/v1/blackboard` `/v1/hitl` | Trace/Span 查询、Prometheus 导出、Blackboard 快照、人工审批 | OpenTelemetry + HITL 护栏 |
| **advanced** | `/v1/market` `/v1/evaluations` `/v1/federation` | 市场匹配、评估运行、联邦节点注册/远程调用 | Agent 市场、离线评估、跨引擎联邦 |
| **supervisor** | `/v1/supervisor` | 监督器状态 / 干预 | 运行时监督与干预 |
| **swarm_status** | `/v1/swarm` | status / agents / federation / canary / checkpoints | Swarm V20 运行时状态查询 |
| **protocol** | `/mcp` `/a2a` | MCP 协议入口 (Streamable HTTP) + A2A Task 协议 | 开放协议生态 |
| **dag_canvas** | `/v1/dag-canvas` | DAG 画布操作（Phase 31，需开关启用） | 前端可视化 DAG 编排 |
| **a2a_tasks** | `/a2a` | A2A Task API（Phase 26，需 `enable_a2a_protocol_v1` 启用） | A2A 任务协议 |

**agent_config REST API 完整端点**:

```
POST   /v1/agent-configs                         # 创建实例
GET    /v1/agent-configs/{instance_id}           # 取单个
PUT    /v1/agent-configs/{instance_id}           # 更新 (OCC: expected_version 不匹配 → 409)
DELETE /v1/agent-configs/{instance_id}           # 删除
POST   /v1/agent-configs/list-visible            # ACL 过滤 (tenant_id + user_id + group_ids)
PUT    /v1/agent-configs/{instance_id}/set-default   # 租户级默认实例
POST   /v1/agent-configs/{instance_id}/resolve-context  # 合并 manifest overrides → 最终上下文
```

**ShareScope 四种可见性**: `private` (仅 owner), `group` (共享给指定组, 数据源自 `group_members`, 由 SCIM 同步或管理台 `/v1/iam/groups` CRUD 写入, 适配器内部展开祖先链递归继承), `tenant` (同租户所有用户), `public` (跨租户所有用户可见); 可见性统一经 PermissionPort (`adapter.authorize`) 判定, 不再直连资源表。ABAC 约束 (OPA rego 策略 / 运行模式 / 主体风险画像 / 资源密级) 可经 `/v1/iam/abac/*` 接口与管理台「ABAC 约束管理」Tab 运行时热管理，无需重启。

## 开发约定

1. **构造注入**：禁止 Service Locator 反模式，Port 依赖通过 `CoreFacade` / `DynamicPortBundle` 单例工厂构造注入
2. **Schema 物理隔离**：引擎表 `agentportcore`，产品表 `product_a`
3. **API 与 Worker 分离**：Control Plane (FastAPI) + Data Plane (Worker) 进程分离，PG 协调
4. **契约先行**：新 Port 实现必须通过 `tests/contracts/test_core_port_protocol.py` 双向契约测试
5. **Mock 优先**：单元测试用 `domain.mocks` Fake Port 隔离，不依赖 LangGraph / eval_engine
6. **架构铁律**：任何 `architecture_boundary_checker` 失败都是**构建阻塞级**错误
7. **覆盖率基线**：`make cov` 生成 `engine/coverage.xml`（配置见 `engine/pyproject.toml` 的 `[tool.coverage]`，排除 tests / alembic / domain.mocks）；当前 engine 套件（unit + router 集成）对 `agentportcore` 包行+分支覆盖约 **39%**，coverage.xml 行率约 **44%**。HTTP router 层主覆盖源为 `engine/tests/integration/test_routers_db.py`：基于真实 Postgres 用 TestClient 端到端覆盖 200/401/404/422/503 五类分支（不 mock adapter，零副作用），已将 `dag_canvas` 9.4%→**55.8%**、`swarm_status`→**82%**、`orchestrator`→**81%**、`server/main`→**70%**；无 PG 时该模块自动跳过，不影响零依赖默认全绿。

## 技术栈

| 域 | 选型 |
|---|---|
| 语言 | Python 3.13+ / TypeScript 5.x |
| 后端框架 | FastAPI + **LangGraph 1.2+** + LangChain 1.3+ + deepagents 0.7+ |
| 前端框架 | Vue 3.x + Vite + pnpm workspace |
| 数据库 | ParadeDB pg18（pgvector + asyncpg + psycopg 双驱动） |
| ORM / 迁移 | SQLAlchemy 2.0 async + Alembic |
| 包管理 | uv workspace (后端) / pnpm workspace (前端) |
| 可观测性 | OpenTelemetry / Prometheus |
| 协议生态 | **MCP** (Streamable HTTP/SSE/stdio) · **A2A** (Task 协议 + Agent Card) · **AG-UI** (12 种事件流) · **Skills** (技能市场) · 全部经 **AAIF** 治理框架合规 |
| 联邦 | FederationRouter P2P 跨节点远程调用（可选，默认关闭） |
| 质量 | pytest 9 / pytest-asyncio / ruff / basedpyright |

## 文档导航

| 文档 | 内容 | 目标读者 |
|------|------|---------|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 完整架构设计文档 | 架构师 / 资深开发者 |
| [docs/ARCHITECTURE_QUICKSTART.md](docs/ARCHITECTURE_QUICKSTART.md) | 三层架构速记图 + 代码示例 + Port 速查表 + 铁律 Checklist | 新开发者 / 快速上手 |
| [docs/ADR-001-port-protocol-source.md](docs/ADR-001-port-protocol-source.md) | `contracts/ports.py` 唯一权威 Port 契约源的决策记录 | 架构决策者 / Reviewer |
| [docs/CHANGELOG.md](docs/CHANGELOG.md) | 版本变更日志（Unreleased / Phase 系列） | 全体开发者 |
| [docs/deployment.md](docs/deployment.md) | 部署指南（Docker / K8s / 环境变量） | 运维 / DevOps |
| [frontend/packages/shared-lib/src/types/ports.ts](frontend/packages/shared-lib/src/types/ports.ts) | Port 协议 TypeScript 类型定义（1:1 映射 contracts） | 前端开发者 |