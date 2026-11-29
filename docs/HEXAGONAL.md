# 契约优先的双核心六边形（端口-适配器）架构

> 本文档是 **代码组织架构** 的权威设计文档，描述 AgentPortCore 的分层模型、双核心拆分、端口-适配器落地、十条铁律与边界检查。它不描述运行时的编排逻辑——项目的编排架构统一为「双态编排（DualState Orch）」，见 [ORCHESTRATION.md](./ORCHESTRATION.md)。
>
> 项目架构全景（核心机制 / 协议栈 / 部署 / 技术栈 / 输入输出契约 / ExecutionMode Fusion / 运行时增强）见 [ARCHITECTURE.md](./ARCHITECTURE.md)；5 分钟速记见 [ARCHITECTURE_QUICKSTART.md](./ARCHITECTURE_QUICKSTART.md)；跨层契约源的决策记录见 [ADR-001-port-protocol-source.md](./ADR-001-port-protocol-source.md)。

---

## 📚 AgentPortCore 文档索引

| 文档 | 读者 | 内容 |
|------|------|------|
| [README.md](../README.md) | 所有人 | 项目总览、特性地图、快速启动 |
| [ARCHITECTURE.md](./ARCHITECTURE.md) | 所有开发者 | 项目架构全景：核心机制 / 协议栈 / 部署 / 技术栈 / I/O 契约 / ExecutionMode |
| **[HEXAGONAL.md](./HEXAGONAL.md)** | **架构师 / 资深后端** | **契约优先的双核心六边形（端口-适配器）：分层模型 / 双核心 / 端口-适配器 / 十条铁律（本文档）** |
| [ORCHESTRATION.md](./ORCHESTRATION.md) | 后端 / 架构师 | 双态编排：外层主骨架 + 四级阶梯规划 |
| [PERMISSION.md](./PERMISSION.md) | 后端 / 安全 | RBAC + ReBAC + ABAC 组合权限 + 独立授权服务 + IAM 管理面 |
| [MEMORY.md](./MEMORY.md) | 后端 | 六层认知记忆架构与协调器 |
| [KNOWLEDGE.md](./KNOWLEDGE.md) | 后端 | RAG / 知识库（ParadeDB 多策略检索管道） |
| [EVALUATION.md](./EVALUATION.md) | 后端 / QA | 三层评测集体系 + 14 维官方框架能力评分 |
| [ARCHITECTURE_QUICKSTART.md](./ARCHITECTURE_QUICKSTART.md) | 新入职者 | 5 分钟快速理解架构 |
| [ADR-001-port-protocol-source.md](./ADR-001-port-protocol-source.md) | 架构师 | 端口协议源码溯源决策记录 |
| [deployment.md](./deployment.md) | SRE / 运维 | 生产部署 Runbook、K8s Helm、DB Migration |

---

## 1. 架构命名

| 层级 | 名称 | 场景 |
|------|------|------|
| **短名 · 日常用语** | 双核心六边形架构（Dual-Core Hexagonal Architecture，缩写 **DCHA**） | 日常沟通 |
| **别名 · 等价说法** | 双核心端口-适配器架构（Dual-Core Ports and Adapters Architecture） | 同一模式的实现视角叫法 |
| **全名 · 正式文档** | 契约优先的双核心六边形架构（Contract-First Dual-Core Hexagonal Architecture，缩写 **CFDCHA**） | 正式文档、对外表述 |

> 「六边形架构」与「端口-适配器架构」是 Alistair Cockburn 2005 年论文中描述**同一结构**的两个名字：
> - **几何视角** → Hexagonal Architecture：中间是核心域，六条边是不同方向的适配器
> - **实现视角** → Ports and Adapters Architecture：Domain 定义 Port 协议，外部技术实现 Adapter
>
> 本项目在经典六边形基础上做了两处核心增强：① Domain Core 按**变化速率**拆分为 `stable` + `dynamic` **双核心**；② 在 Domain 之下增设 **Layer 0 跨包契约层**（`contracts/` + `shared/`）作为地基层，强调「先定义 Protocol 再实现 Adapter」的 Contract-First 原则，故名 CFDCHA。
>
> ⚠️ 本结构用于**代码组织**；项目的**编排架构**统一为「双态编排（DualState Orch）」，二者不可混淆。

---

## 2. 设计目标与核心理念

1. **契约优先（Contract-First）**：所有跨层、跨包交互先定义 `Protocol`（Python `Protocol` / `runtime_checkable`），再由适配器实现。禁止上层直连下层内部 Service。
2. **依赖方向单调**：`Layer 4 → 3 → 2 → 1 → 0`，数字越小越基础、越被依赖、变化越慢。不允许反向依赖。
3. **双核心按变化速率拆分**：把稳定不变的系统能力（权限 / 配额 / 一致性 / 数据模型 / 引擎路由 / 工具风险）放入 `stable`，把高频迭代的运行时能力（规划 / 协作 / 语义 / 干预）放入 `dynamic`，二者通过 Facade Port 解耦，互不触碰内部实现。
4. **端口聚合，减少耦合面**：上层不直接持有十几个 Port，而是通过 `CoreFacadePort`（stable）与 `DynamicPortBundlePort`（dynamic）两个聚合门面一次性注入。
5. **边界静态强制**：`architecture_boundary_checker.py` 十条铁律在编译期 / CI / pre-commit 静态验证 import 边界，违规即构建阻塞。
6. **技术可替换**：出站适配器（Postgres / SpiceDB / OPA / LLM Gateway / 对象存储 / 向量库）全部经 Port 抽象，可按部署模式切换实现，领域层零感知。

---

## 3. Layer 0–4 分层模型

**数字越小越基础 / 越被依赖 / 变化越慢。Layer 0 = 地基。**

| Layer | 名称 | 物理目录 | 变化速率 | 铁律约束 |
|-------|------|---------|---------|---------|
| **4** | 产品消费层 | `apps/product_a/`、`frontend/` | 产品级（季度/年度） | 铁律不约束 |
| **3** | 适配器层 | `server/`、`agents/`、`interfaces/`、`infrastructure/`、`protocol/`、`adapters/`、`orchestrator/`、`planning/` | 技术栈级 | Rule 1–3 |
| **2** | 应用门面层 | `application/`（`deps.py` + `use_cases/`） | 业务流级 | Rule 4–6 |
| **1** | 领域核心层 | `domain/stable/`、`domain/dynamic/`、`domain/ports/`、`domain/entities/`、`domain/value_objects/` | stable=季度, dynamic=周/日 | Rule 7–9 |
| **0** | 跨包契约层 | `contracts/`、`shared/` | 跨包级（最慢） | Rule 10（Core 不能反向依赖） |

**依赖方向**：`Layer 4 → 3 → 2 → 1 → 0`（单调递减，禁止反向）。

各层职责：
- **Layer 4 产品消费层**：最外层消费者，通过 HTTP 或 EnginePort Protocol 调用 Engine，不被铁律约束。
- **Layer 3 适配器层**：外围技术翻译。入站方向（FastAPI / CLI / SSE / 协议栈）把外部请求翻译成 Application use_case 调用；出站方向（Postgres / LLM Gateway / EventBus / Sandbox / SpiceDB / OPA）把 Domain Port 翻译成具体技术调用；独立服务 `authz_service/` 也属此层。
- **Layer 2 应用门面层**：统一编排入口，`use_cases/` 收口业务流（双态编排主骨架 `main_skeleton_runner` 即在此层），`deps.py` 是 Application 层唯一的 Service 访问入口。
- **Layer 1 领域核心层**：最内层，按变化速率拆 stable + dynamic 双核心，定义全部 Port Protocol 与领域实体。
- **Layer 0 跨包契约层**：地基层，被所有层依赖，变化最慢。`contracts/ports.py` 是 Layer 2 → Layer 1 的最小跨层契约；`contracts/observability` 是全层允许的横切关注点（Prometheus 指标）。

---

## 4. 双核心拆分（Layer 1）

Domain Core 按**变化速率**拆为两个子域，各自有独立的端口聚合门面，互不 import 对方内部实现。

### 4.1 Stable Core（稳定域，季度/年度级变化）

唯一对外 Facade：`CoreFacadePort`，聚合 **6 个端口组** + 时钟注入：

| 端口组 | 职责 | 定义位置 |
|--------|------|---------|
| `PermissionPort` | 授权判定（组合权限，见 PERMISSION.md） | `contracts/ports.py` + `domain/ports/acl.py` |
| `QuotaPort` | 配额：tokens / daily_calls / concurrency / execution_time 多维度 | `contracts/ports.py` |
| `ConsistencyPort` | CAS Lease 分布式抢占 | `contracts/ports.py` |
| `DataModelPort` | 通用 CRUD + query | `contracts/ports.py` |
| `EngineServicePort` | engine 路由 | `contracts/ports.py` |
| `ToolRiskPort` | 工具风险评估 | `contracts/ports.py` |
| `ClockPort` | 时钟注入（解耦时间，便于熔断 / 配额测试） | `domain/stable/ports/clock.py` |

实现：`domain/stable/services/core_facade_impl.py`，工厂 `get_core_facade()` / `get_core_facade_with_clock()`。

### 4.2 Dynamic Core（动态域，周/日/运行时级变化）

统一端口包：`DynamicPortBundlePort`，聚合 **4 个端口组**：

| 端口组 | 职责 | 定义位置 |
|--------|------|---------|
| `PlanningPort` | DAG 计划生命周期：节点 CRUD / 单节点执行控制 / 拓扑重算 / replan（双态编排出入口） | `contracts/ports.py` + `domain/dynamic/ports/port_groups.py` |
| `CollaborationPort` | 多 Agent 协作：加权共识（BoundedCollaboration）+ 联邦路由 | 同上 |
| `SemanticPort` | 复杂度驱动分解 + 记忆检索 | 同上 |
| `InterventionPort` | 三层评估 + 熔断 + 运行时干预 | 同上 |

实现：`domain/dynamic/services/port_group_impl.py`（含 CircuitBreaker 半开状态机），工厂 `get_dynamic_bundle()`。

动态域还承载高频运行时组件：`Replanner` S1–S4、`CapabilityGraph`（Agent 能力图谱 + 心跳）、`PlanMemory`（pgvector + 内存双后端向量检索）、`DagPlanBuilderV2`、`SubagentExecutor`、`ConditionalExpressionEvaluator` 等。

### 4.3 子系统端口（`domain/ports/`）

`domain/ports/` 目录下还定义了大量**子系统级 Port**，由对应出站适配器实现，供 Application / Dynamic Core 通过聚合门面或直接注入使用，例如：`acl.py`、`run_repository.py`、`llm_gateway.py`、`event_bus.py`、`memory_orchestration.py`、`knowledge_base.py`、`vector_store.py`、`checkpoint_store.py`、`lease_manager.py`、`skill_repository.py`、`sandbox.py`、`tenant_repository.py`、`tool_registry.py`、`mcp_client.py`、`chunker.py`、`doc_parser.py`、`embeddings.py`、`reranker.py`、`queue.py` 等。这些 Port 是「端口-适配器」模式在各子系统的具体落地（权限 / 编排 / 记忆 / 知识库 / 可观测 等的独立文档分别深入）。

---

## 5. 端口-适配器模式落地

### 5.1 双层跨层契约源（非重复设计）

```
contracts/ports.py                          ← Layer 2 → Layer 1 最小跨层契约
  （Application / Adapter 可见；只暴露跨层必需的精简方法）

domain/dynamic/ports/port_groups.py         ← Core 内部完整接口
  （含 PlanningPort.get_plan_state / insert_step、
     CollaborationPort.start_bounded_collaboration、
     InterventionPort.get_execution_trace 等细粒度方法；仅 Core 内部与 deps.py 工厂可见）
```

`contracts/ports.py` 顶部 docstring 明确声明：它是 **Layer 2 Application → Layer 1 Domain Core 的精简跨层契约**，Application 层必须 import 此文件的 Protocol，禁止直连 `domain/stable/services` 或 `domain/dynamic/services`。Router / Adapter 层通过 `domain.dynamic` 的 re-export（`get_dynamic_bundle`）拿到完整端口实例。决策背景见 [ADR-001-port-protocol-source.md](./ADR-001-port-protocol-source.md)。

### 5.2 依赖注入（DI）

- **构造注入**（推荐）：Service 类把 Port 依赖声明为字段，由调用方在构造时传入。禁止 Service Locator 反模式。
- **单例桥接**：`application/deps.py` 是 Application 层**唯一**允许访问 `domain.*.services` 的入口，内部用工厂函数延迟 import 实现类，对外暴露 `get_core_facade()` / `get_dynamic_bundle()` 等。
- **可测试性**：单元测试用 `domain.mocks` 提供的 Fake Port 隔离，不依赖 LangGraph / 真实 DB。
- **双向契约测试**：新 Port 实现必须通过 `tests/contracts/test_core_port_protocol.py`（Fake 与真实实现的行为一致性校验）。

### 5.3 入站 / 出站适配器

| 方向 | 示例 | 物理位置 |
|------|------|---------|
| 入站（驱动侧） | FastAPI REST Router、CLI、SSE Telemetry、MCP Server、A2A、AG-UI | `server/`、`adapters/`、`interfaces/`、`protocol/` |
| 出站（被驱动侧） | Postgres 仓储、LLM Gateway、PG LISTEN/NOTIFY 事件流、SpiceDB / OPA 客户端、对象存储、向量库、Sandbox | `infrastructure/` |
| 独立服务 | `authz-service`（FastAPI :5052，授权决策管线） | `authz_service/` |

出站适配器全部实现对应 `domain/ports/*.py` 中的 Protocol，可在不同实现间切换（如权限适配器 `postgres` / `authz_service` / `memory` 三模式，见 [PERMISSION.md](./PERMISSION.md)；向量库 `pgvector` / `milvus` / `qdrant`，见 [KNOWLEDGE.md](./KNOWLEDGE.md)）。

---

## 6. 十条铁律与架构边界检查

> 由 `engine/src/agentportcore/engine/architecture_boundary_checker.py` 在编译期静态验证，CI（`.github/workflows/ci.yml`）与 `.pre-commit-config.yaml` 门禁强制执行。**任何铁律失败都是构建阻塞级错误。**

```
┌──────────────────────────────────────────────────────────────┐
│ Rule 1  adapter_no_domain_services                          │
│ Rule 2  adapter_no_dynamic_service_reexport   [v2.0 新增]   │
│ Rule 3  adapter_no_stable_service_reexport    [v2.0 新增]   │
│ ─────────────────────────────────────────────────────────── │
│ Rule 4  application_no_domain_services                       │
│ Rule 5  application_no_dynamic_service_reexport              │
│ Rule 6  application_no_stable_service_reexport               │
│ ─────────────────────────────────────────────────────────── │
│ Rule 7  stable_no_dynamic                                   │
│ Rule 8  dynamic_no_stable_internal                          │
│ Rule 9  core_no_domain_services_top                        │
│ ─────────────────────────────────────────────────────────── │
│ Rule 10 core_no_contracts_infra                             │
└──────────────────────────────────────────────────────────────┘
```

### Adapter ↔ Core（Rule 1–3）
- **Rule 1**：Adapter / Agents 层禁止 `import domain.*.services.*` 内部实现
- **Rule 2**：禁止从 `domain.dynamic` 顶层 re-export 中 import Service 类
- **Rule 3**：禁止从 `domain.stable` 顶层 re-export 中 import Service 类

### Application ↔ Domain（Rule 4–6）
- **Rule 4**：Application 层禁止直接 `import domain.*.services.*` 内部实现
- **Rule 5 / 6**：禁止从 domain 顶层 re-export Service 类。**唯一合法路径**：`application/deps.py` 工厂函数

### Core 内部 stable/dynamic 隔离（Rule 7–9）
- **Rule 7**：stable 层禁止 import dynamic 层任何符号
- **Rule 8**：dynamic 层禁止 import stable 层 `services.*` 内部实现（只能通过 `CoreFacadePort` 间接访问）
- **Rule 9**：stable/dynamic 内部禁止 import `domain.services.*` 老顶层路径 —— 必须分流到 `stable.services` 或 `dynamic.services`

### Core ↔ Contracts（Rule 10）
- **Rule 10**：Core 内部禁止 import `contracts.llm / storage / auth / knowledge` 等基础设施模块
- ✅ 唯一豁免：`contracts.observability`（Prometheus 指标，横切关注点）

### 合理豁免路径

| 路径 | 豁免原因 |
|------|----------|
| `server/startup/*.py` | Service 注册 bootstrap（`set_logger` 等） |
| `application/deps.py` | DI 工厂延迟 import（Application 层唯一 Service 访问入口） |
| `contracts.observability` | shared 横切关注点，全层允许 |
| `TYPE_CHECKING` 块 / `__init__.py` / `tests/` / `conftest.py` | 仅类型注解或测试，不产生运行时依赖 |

### Service 类分级表（边界检查器白名单口径）

| 层级 | 类型 | 示例 | 对外暴露 |
|------|------|------|----------|
| 🔴 Service 类 | Core 内部实现 | `DagPlanBuilder`, `GovernanceEngine` | ❌ 已从 `__all__` 移除 |
| 🟠 单例 / 枚举 | 迁移中临时放行 | `governance`, `RiskLevel` | ⚠️ 白名单放行（渐进式迁移到 Port） |
| 🟡 DTO / Enum | Adapter 层构造请求需要 | `BuildPlanInput`, `ComplexityLevel` | ✅ 保持公开 |
| 🟢 Port + 工厂 | 架构契约 | `PlanningPort`, `get_dynamic_bundle`, `CoreFacadePort` | ✅ 保持公开 |

### 运行铁律检查

```bash
uv run python -m agentportcore.engine.architecture_boundary_checker .
```

---

## 7. 目录结构树形图

```
AgentPortCore（契约优先的双核心六边形架构 CFDCHA）
│
├── Layer 0  跨包契约层（地基层，变化最慢）
│   ├── contracts/src/agentportcore/contracts/
│   │   ├── ports.py            ★ Layer 2 → Layer 1 最小跨层契约（CoreFacadePort / DynamicPortBundlePort + 10 端口组）
│   │   ├── run.py · dag_session.py · orchestration.py · collaboration.py ...（跨包 DTO / 事件契约）
│   │   └── observability/      横切关注点（全层唯一豁免）
│   └── shared/                  跨包共享工具
│
├── Layer 1  领域核心层（最内，stable + dynamic 双核心）
│   ├── domain/stable/           ★ 稳定域（季度/年度级）
│   │   ├── ports/core_facade.py   CoreFacadePort（6 端口组聚合门面）
│   │   ├── ports/clock.py          ClockPort（时钟注入）
│   │   └── services/core_facade_impl.py
│   ├── domain/dynamic/          ★ 动态域（周/日/运行时级）
│   │   ├── ports/port_groups.py    DynamicPortBundlePort（4 端口组聚合，Core 内部完整接口）
│   │   ├── ports/port_schema_contract.py
│   │   └── services/  port_group_impl · replanner(S1-S4) · capability_graph · plan_memory
│   │                   dag_plan_builder_v2 · subagent_executor · conditional_expr_engine ...
│   ├── domain/ports/            ★ 子系统级 Port（acl / run_repository / llm_gateway / event_bus /
│   │                             memory_orchestration / knowledge_base / vector_store / checkpoint_store /
│   │                             lease_manager / skill_repository / sandbox / tenant_repository / ...）
│   ├── domain/entities/         DagPlan / DagSession / Run / ContentBlock / Flow / ExecutionMode ...
│   ├── domain/value_objects/    roles.py（RBAC 角色矩阵）等
│   └── domain/mocks/            Fake Port（单元测试隔离）
│
├── Layer 2  应用门面层（统一编排入口）
│   └── application/
│       ├── deps.py                ★ DI 工厂（Application 层唯一 Service 访问入口）
│       └── use_cases/             双态编排主骨架 main_skeleton_runner + 四级阶梯规划 dag_plan（见 ORCHESTRATION.md）
│
├── Layer 3  适配器层
│   ├── 入站：server/（FastAPI + Routers，含 iam 权限管理面）· adapters/ · interfaces/（CLI + MCP Client）
│   ├── 出站：infrastructure/（postgres / event_bus / knowledge / llm_gateway / checkpoint /
│   │          authz / cache / audit / sandbox / embeddings / rerankers / memory / observability / federation ...）
│   ├── 协议：protocol/（MCP / A2A / AG-UI，AAIF 治理）
│   ├── Agent：agents/（含 memory/ 六层认知记忆，见 MEMORY.md）
│   ├── 规划运行时：orchestrator/ · planning/（25+ 模块，双态编排内核组件）
│   └── 独立服务：authz_service/（授权决策，见 PERMISSION.md）
│
└── Layer 4  产品消费层
    ├── apps/product_a/   Product BFF
    └── frontend/         Vue 3 前端
```

---

## 8. 与子系统的关系（交叉链接）

六边形架构是**代码组织骨架**，四大运行时子系统在其上各自独立成篇：

| 子系统 | 端口/落地位置 | 独立文档 |
|--------|-------------|---------|
| 编排 | `application/use_cases/main_skeleton_runner.py` + `dag_plan.py`；`PlanningPort` / `dynamic/services` | [ORCHESTRATION.md](./ORCHESTRATION.md) |
| 权限 | `domain/ports/acl.py`（`PermissionPort`）；`infrastructure/authz/` + `authz_service/` | [PERMISSION.md](./PERMISSION.md) |
| 记忆 | `domain/ports/memory_orchestration.py`；`agents/memory/`（`CognitiveMemoryOrchestrator`） | [MEMORY.md](./MEMORY.md) |
| 知识库 / RAG | `domain/ports/knowledge_base.py` / `vector_store.py` / `chunker.py` / `doc_parser.py`；`infrastructure/knowledge/` | [KNOWLEDGE.md](./KNOWLEDGE.md) |
| 评测 | `eval/` + `evaluation/`（跨包契约 `contracts/sut.py`） | [EVALUATION.md](./EVALUATION.md) |

---

## 9. 开发约定与 Checklist

新增或修改代码时，对照以下 Checklist：

1. **是否新增了跨层调用？** 必须先在对应层定义 `Protocol`，再实现 Adapter；禁止直连下层 Service。
2. **是否 import 了 `domain.*.services.*`？** Adapter / Application 层一律禁止，必须走 Port + 工厂。
3. **stable 与 dynamic 是否互相触碰内部实现？** 只能经 `CoreFacadePort` / `DynamicPortBundlePort` 间接访问。
4. **是否通过 `deps.py` 拿 Service？** Application 层唯一合法入口；新代码优先构造注入。
5. **是否跑了铁律检查？** `uv run python -m agentportcore.engine.architecture_boundary_checker .` 必须全绿。
6. **是否破坏了跨层契约？** 改 `contracts/ports.py` 需同步评估对 Application / Adapter 的影响，并更新 `frontend/packages/shared-lib/src/types/ports.ts` 的 1:1 类型映射。
7. **是否新增了 Port 实现？** 必须补 `tests/contracts/test_core_port_protocol.py` 双向契约测试。