# AgentPortCore

> 分布式多 Agent 编排平台 — **契约优先的双核心六边形架构（CFDCHA），短名 DCHA**。
> Domain Core 按变化速率拆分为 **stable + dynamic 双核心**，**UnifiedOrchestrator**（LangGraph 1.2+ StateGraph）驱动 L1-L4 复杂度路由编排，**Swarm V20** 提供 PG 配置驱动的动态路由，**Workflow-Led 主骨架**（trigger→plan→security_gate→approval→execute→closure）统一确定性外壳与内核 DagPlan。
> 运行时配套 **认知记忆分层架构**（core / semantic / episodic / procedural / session / working 六层）和 **输入输出结构化契约**（RunInputPayload + ContentBlock），PostgreSQL 单库承担持久化 + CAS Lease + LISTEN/NOTIFY。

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
| **4** | 产品消费层 | `apps/product_a/`、`apps/product_b/`、`frontend/` | 产品级（季度/年度） | 铁律不约束 |
| **3** | 适配器层 | `server/`、`agents/`、`interfaces/`、`infrastructure/`、`protocol/`、`adapters/`、`orchestrator/`、`planning/` | 技术栈级 | Rule 1-3 |
| **2** | 应用门面层 | `application/`、`apps/product_b/facade.py` | 业务流级 | Rule 4-6 |
| **1** | 领域核心层 | `domain/stable/`、`domain/dynamic/`、`domain/ports/`、`domain/entities/` | stable=季度, dynamic=周/日 | Rule 7-9 |
| **0** | 跨包契约层 | `contracts/`、`shared/` | 跨包级（最慢） | Rule 10（Core 不能反向依赖） |

依赖方向：`Layer 4 → 3 → 2 → 1 → 0`（单调递减）

---

## 契约优先的双核心六边形架构（Layer 0-4）

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ Layer 4 — 产品消费层（可选，最外）                                            │
│                                                                              │
│  apps/product_a/（HTTP 远程消费）  apps/product_b/（进程内直调） frontend/    │
│  通过 contracts.EnginePort 调用 Layer 3 Engine API                            │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │ HTTP / EnginePort (可选消费路径)
┌──────────────────────────────────▼───────────────────────────────────────────┐
│ Layer 3 — 适配器层（外围，技术翻译 + 编排运行时）                              │
│                                                                              │
│ 【入站方向】interfaces/cli  server/routers  adapters/cli_adapter  agents/    │
│ 【编排运行时】orchestrator/（UnifiedOrchestrator L1-L4） planning/（规划管道）│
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
│  application/engine_orchestrator.py  application/deps.py（DI 工厂）          │
│  apps/product_b/facade.py（进程内直调槽位）                                  │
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

## 十条架构铁律（DCHA 边界静态检查）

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
│       │   └── use_cases/      #   run_executor / agent_stream / dag_plan / flow_run / memory_service / ...
│       ├── orchestrator/       # ⭐ Layer 3 编排运行时 — UnifiedOrchestrator (LangGraph StateGraph)
│       │   ├── unified_orchestrator.py   #   L1-L4 复杂度路由 + 8 节点 StateGraph
│       │   ├── complexity_evaluator.py    #   ComplexityEvaluator 统一复杂度判定
│       │   ├── security_gate.py          #   四层安全闸门
│       │   ├── collaboration_node.py     #   协作共识节点
│       │   ├── plan_review_node.py       #   计划评审节点
│       │   └── state.py / multiagent_state.py / canary.py / clarify.py / ...
│       ├── planning/           # ⭐ Layer 3 规划管道 — 25+ 模块
│       │   ├── execution_service.py  llm_gateway.py  models.py
│       │   ├── preflight.py  validator.py  quality_gate.py
│       │   ├── plan_memory_service.py  plan_learning.py  task_decomposition.py  bounded_collaboration.py
│       │   └── ...
│       ├── agents/             # Layer 3 适配器层 — Agent 实现 + LangGraph middleware
│       │   ├── swarm_v20/      #   Swarm V20 配置驱动动态路由（默认启用）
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
├── orchestrator/               # ⚠️ DEPRECATED — 废弃 shim，re-export 自 engine.application.orchestrator
├── apps/                       # Layer 4 产品消费层（可选，最外）
│   ├── product_a/              #   HTTP 远程消费引擎 API
│   └── product_b/              #   Layer 2 Facade 进程内直调槽位
├── mcp_ecosystem/              # 外置多模态 MCP Server（独立进程）
│   └── tools/                  #   ocr / vision / image_gen / system
├── frontend/                   # pnpm workspace（admin-console / product-a / product-b）
├── docs/                       # 架构文档 + ADR + CHANGELOG
├── alembic.ini / engine/alembic/
├── docker-compose.yml / docker-compose.dev.yml / docker-compose.prod.yml
├── pyproject.toml              # uv workspace (contracts / shared / engine / apps / mcp_ecosystem)
├── Makefile                    # 本地开发 & 运维命令
├── .pre-commit-config.yaml     # 含 architecture-boundary-check + pytest
└── .github/workflows/ci.yml    # 含 architecture-boundary-check 必过关卡
```

## UnifiedOrchestrator — L1-L4 复杂度路由编排

`engine/orchestrator/unified_orchestrator.py` 是 AgentPortCore 的**默认编排引擎**，基于 LangGraph `StateGraph` 构建，单一入口 `build_unified_orchestrator()`。

### 复杂度路由（L1-L4）

`ComplexityEvaluator.evaluate()` 输出 `ComplexityAssessment`（level / subtask_count / needs_parallel / needs_reflection / needs_deep_search / target_agents / reasoning），据此路由到 4 条执行路径：

| 层级 | 场景 | 执行路径 | LangGraph 原语 |
|------|------|---------|----------------|
| **L1** | 简单对话 | `direct_run_node` → 单 Agent 直接执行 | `create_react_agent` |
| **L2** | 串行子任务 | `plan_node`（模板计划）→ `execute_waves` | `Command(goto=...)` |
| **L3** | 并行 fan-out | `plan_node`（LLM 结构化计划）→ `execute_waves` 并行 | `Send()` 动态 fan-out + reducer 合并 |
| **L4** | 深度编排 | `deep_dispatch_node` → 构建子 UnifiedOrchestrator 实例嵌套 | 递归 StateGraph |

### StateGraph 节点

```
START → analyze ──┬── L1 ──→ direct_run ──────────────────────→ END
                  ├── L2/L3 → plan → plan_review → security_gate
                  │                                    │
                  │                          ┌─────────┴─────────┐
                  │                          ↓                   ↓
                  │                    execute_waves        collaboration_consensus
                  │                          │                   │
                  │                    _execute_single_task      │
                  │                          │                   │
                  └── L4 ──→ deep_dispatch ─┴───────────────────→ END
```

核心节点：`analyze`（复杂度判定 + 澄清）、`direct_run`、`plan`、`plan_review`、`security_gate`（四层安全闸门）、`execute_waves`（Wave 级并行）、`_execute_single_task`、`validate`、`collaboration_consensus`、`deep_dispatch`。

### 关键机制

| 机制 | 实现 |
|------|------|
| 并行状态合并 | `Annotated[dict, _merge_dict]` + `Annotated[list, _list_extend]` reducer 处理多节点并发写冲突 |
| Checkpoint | `AsyncPostgresSaver` 自动初始化（psycopg AsyncConnection 直构造） |
| OTel 全链路 | `_tracer_span` contextmanager 包裹所有核心节点，自动注入 thread_id / complexity_level |
| 熔断器 | Redis 租户级 + 全局 circuit breaker（失败记录 / 成功复位） |
| 循环工程 | `plan_review` + `quality_gate` 驱动 replan 循环 |

## 多 Agent 自主规划与 Workflow 整合架构

重构后采用 **Workflow-Led 主骨架 + DagPlan 内核** 的双层编排：外层是确定性的固定工作流骨架（`FlowDefinition`），内层是 LLM 生成的动态 DagPlan，由 `flow_run` 用例驱动骨架执行，在 `execute` 节点委托 UnifiedOrchestrator 运行内核 DagPlan。

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ 多 Agent 自主规划 + Workflow 整合架构                                         │
│                                                                              │
│  RunInputPayload ──► trigger ──► plan ──► security_gate ──► approval         │
│  (输入契约)        (START)     (PLAN)    (SECURITY_GATE)     (APPROVAL)      │
│                                                                              │
│    ┌─────────────────────────────────────────────────────────────────────┐   │
│    │ approval 条件分支                                                   │   │
│    │  ├─ approved ─────────────► execute ──► closure ──► end              │   │
│    │  └─ rejected / timeout ──► closure ──► end                           │   │
│    │                              (CLOSURE)      (END)                    │   │
│    └─────────────────────────────────────────────────────────────────────┘   │
│                                                                              │
│    sla_monitor (SLA 守护节点，后台监控成本与延迟，不在主链路)                │
│                                                                              │
│  ▲ 外层骨架由 FlowRunUseCase 驱动执行（application/use_cases/flow_run.py）   │
│  ┌────────────────────────────────────────────────────────────────────────┐  │
│  │ 固定 DAG Workflow 执行引擎 (FlowRunUseCase)                            │  │
│  │                                                                        │  │
│  │  run_async(initial_input)                                              │  │
│  │   ├─ FlowDefinition.validate()  DAG 合法性校验                         │  │
│  │   ├─ 从 start_node_id 出发，逐节点 execute_node()                      │  │
│  │   │    ├─ START     四层安全门禁 + SlaMonitor 启动                     │  │
│  │   │    ├─ PLAN      build_plan_tiered() 生成 DagPlan（含 PlanMemory）  │  │
│  │   │    ├─ SECURITY_GATE  security_gate_node 风险分级                   │  │
│  │   │    ├─ APPROVAL  approval_node（auto_approve / force_reject）       │  │
│  │   │    ├─ EXECUTE   execute_dag_with_replan 执行 DagPlan               │  │
│  │   │    ├─ SLA       SlaMonitor 启动/续期                               │  │
│  │   │    ├─ CLOSURE   SlaMonitor 停止 + closure_node 合规闭环            │  │
│  │   │    ├─ SUBFLOW   execute_subflow 子流程嵌套                         │  │
│  │   │    └─ AGENT/CODE/PARALLEL/CONDITION/END 通用节点                   │  │
│  │   ├─ select_next_edges()  条件边解析 + 并行分支汇合 + fallback 回退     │  │
│  │   ├─ SLA 超时 / 节点失败 → 强制跳转到 CLOSURE 节点                     │  │
│  │   └─ 结束 → cognitive_orchestrator.consolidate_after_run 记忆固化      │  │
│  │                                                                        │  │
│  │  持久化：FlowDefinition 可由 flow_loader 从 PG 加载（支持热更新），    │  │
│  │         失败回退到 MainWorkflowBuilder 内置骨架                         │  │
│  └────────────────────────────────────────────────────────────────────────┘  │
│                                                                              │
│    │                                                                         │
│    ▼  execute 节点委托内核                                                   │
┌───┴──────────────────────────────────────────────────────────────────────────┐
│ 内核：动态 DagPlan (UnifiedOrchestrator)                                      │
│                                                                              │
│  analyze（复杂度判定 L1-L4）                                                  │
│    ├─ L1 单任务 ──► direct_run                                               │
│    └─ L2+ ──► plan (TaskSpec/TaskPlan)                                       │
│                  │                                                            │
│                  ▼ PlanMemory 缓存检索（命中则跳过 Planner）                  │
│       ┌────────────────────────────────────────────────────────────┐         │
│       │ PlanMemoryService.search(query, complexity, tenant_id)     │         │
│       │  ├─ 嵌入缓存：内存 dict (TTL=3600s) + Redis (pm:embed:)    │         │
│       │  └─ PlanMemoryRetriever.retrieve → PG Hybrid Search        │         │
│       │       pgvector BQ+HNSW 向量 + tsvector 全文 + RRF 融合      │         │
│       │       + 时间衰减 (half_life=720h) + 推荐字段 LEFT JOIN      │         │
│       │       阈值过滤 similarity ≥ min_similarity(0.85), top_k=50  │         │
│       └────────────────────────────────────────────────────────────┘         │
│                  │                                                            │
│         ┌────────┴────────┐                                                   │
│         ▼ 命中             ▼ 未命中                                           │
│    复用 plan_json     Planner 生成新计划                                      │
│    (plan_memory_hit)   │                                                       │
│                        ▼ 写回缓存                                             │
│             ┌──────────────────────────────────────────────┐                 │
│             │ PlanMemoryRetriever.store()                  │                 │
│             │  embed(query) → plan_memory_v20 表持久化      │                 │
│             └──────────────────────────────────────────────┘                 │
│                  │                                                            │
│                  ▼                                                            │
│              plan_review ──► execute_waves (Wave 级并行)                       │
│                                  ├─ validate                                  │
│                                  ├─ collaboration_consensus                   │
│                                  └─ deep_dispatch (L4 递归)                   │
│                                                                              │
│  执行后反馈闭环：                                                             │
│   PlanMemoryService.write_feedback ──► PlanLearningMiddleware._complete_     │
│   feedback 更新 success_rate；collect_plan_execution_deviation 收集规划-执行 │
│   偏差，喂回 plan_feedback 供后续检索排序参考                                 │
│                                                                              │
│  DynamicExecutionModeClassifier：节点执行前根据历史延迟/错误率动态重分类     │
│  ExecutionMode（COLLABORATIVE / ISOLATED / HYBRID），每节点限频 3 次切换     │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 固定骨架（Workflow-Led）

主工作流骨架由 `MainWorkflowBuilder` 构建为 `FlowDefinition`，主链路为线性流程，approval 节点带条件分支，另有 `sla_monitor` 后台守护节点：

```
trigger → plan → security_gate → approval ──approved──→ execute → closure → end
                                            └─rejected/timeout─→ closure
```

| 节点 | 类型 | 职责 |
|------|------|------|
| `trigger` | START | 接收结构化输入，初始化 Blackboard |
| `plan` | PLAN | 调用 Planner 生成内核 DagPlan |
| `security_gate` | SECURITY_GATE | 风险分级（LOW/MEDIUM/HIGH/CRITICAL），仅判风险不 interrupt |
| `approval` | APPROVAL | 人工审批闭环（LOW 自动通过 / MEDIUM 通知 / HIGH+ 阻塞） |
| `execute` | EXECUTE | 执行内核 DagPlan（委托 UnifiedOrchestrator） |
| `sla_monitor` | SLA | 后台守护节点，监控成本与延迟 |
| `closure` | CLOSURE | 合规闭环（审计 / 脱敏 / 资源释放 / 合规校验） |

骨架由 `MainWorkflowBuilder` 构建：
`engine/src/agentportcore/engine/domain/dynamic/services/main_workflow.py`

节点处理器：`security_gate_node` / `approval_node` / `closure_node` 在 `domain/dynamic/services/workflow_nodes.py`；`plan_node` 在 `orchestrator/unified_orchestrator.py`；`trigger` / `execute` 由 `application/use_cases/flow_run.py` 统一调度。

领域模型位于 `domain/entities/flow.py`：`FlowDefinition` / `FlowNode` / `FlowEdge` / `FlowNodeType`（16 种节点类型），支持子流程嵌套与运行时指标采集。

### 内核 DagPlan（动态规划）

内核 DagPlan 由 UnifiedOrchestrator 的 `plan` 节点生成，包含：
- `TaskSpec`：任务规格（task_id / agent_slug / description / depends_on / can_parallel / tool）
- `TaskPlan`：DAG 拓扑（tasks + synthesis_task_id + reasoning，内置 task_id 去重、依赖存在性校验、循环依赖检测）
- 执行时由 `execute_waves` 按 Wave 级并行调度

### 运行时动态 ExecutionMode 重分类

`DynamicExecutionModeClassifier`（`domain/dynamic/services/dynamic_execution_mode.py`）在节点执行前根据历史延迟、错误率、Blackboard 状态动态重分类 ExecutionMode（COLLABORATIVE / ISOLATED / HYBRID），支持 LLM 辅助决策（可关闭），每节点限频 3 次切换。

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

应用层门面：`application/use_cases/memory_service.py`（`pre_run_memory_boost` / `post_run_memory_consolidation`）。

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

## Swarm V20 — PG 驱动的动态路由体系

SwarmV20Agent 是 AgentPortCore 的**默认推荐编排引擎**（与 UnifiedOrchestrator 并存，通过 canary 分流），核心设计是"配置即路由"：路由决策完全由 PostgreSQL 中的配置表驱动。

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
| **auth** | `/v1/auth` | 登录 / 注册 / 验证码 / JWT 刷新 | 用户认证（argon2 + JWT） |
| **core** | `/v1/agents` `/v1/runs` `/v1/threads` | 注册表、Run CRUD、Thread、消息 | Agent 注册 → 调度执行 → 会话消息全链路 |
| **orchestrator** | `/v1/orchestrator` | `POST /run` · `GET /info` · `POST /assess-complexity` | UnifiedOrchestrator L1-L4 编排入口（SSE 流） |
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