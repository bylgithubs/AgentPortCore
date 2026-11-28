# AgentPortCore 架构文档

# 📚 AgentPortCore 文档索引

| 文档 | 读者 | 内容 |
|------|------|------|
| [ARCHITECTURE.md](./ARCHITECTURE.md) | 所有开发者 | 架构全景图、DDD 分层、核心数据流 |
| [deployment.md](./deployment.md) | SRE / 运维 | 生产部署 Runbook、K8s Helm、DB Migration 管理 |
| [ARCHITECTURE_QUICKSTART.md](./ARCHITECTURE_QUICKSTART.md) | 新入职者 | 5 分钟快速理解架构 |
| [ADR-001-port-protocol-source.md](./ADR-001-port-protocol-source.md) | 架构师 | 端口协议源码溯源决策记录 |
| [unique-features.md](./unique-features.md) | 产品/客户 | AgentPortCore 独有特性列表 |
| [sandbox-api.md](./sandbox-api.md) | Sandbox 开发者 | 沙箱 API 规范 |
| [CHANGELOG.md](./CHANGELOG.md) | 所有人 | 版本迭代记录 |
| [openapi.json](./openapi.json) | API 消费者 | OpenAPI 3.0 规范 |

---



> 分布式多 Agent 编排平台 — 契约优先的双核心六边形架构（CFDCHA）+ PostgreSQL 单库零额外依赖

---

## 架构命名

### 短名 · 日常用语
**双核心六边形架构**（Dual-Core Hexagonal Architecture，缩写 DCHA）

### 别名 · 等价说法
**双核心端口-适配器架构**（Dual-Core Ports and Adapters Architecture）

> "六边形架构"和"端口-适配器架构"是同一个模式的两个名字。
> Alistair Cockburn 在 2005 年论文中同时用两个叫法描述同一结构：
> - 从**几何视角**叫 Hexagonal Architecture（六边形架构）—— 中间是核心域，六条边是不同方向的适配器
> - 从**实现视角**叫 Ports and Adapters Architecture（端口-适配器架构）—— Domain 定义 Port 协议，外部技术实现 Adapter
>
> 本项目 Domain Core 按变化速率拆分为 **stable + dynamic 双核心**，这是对经典六边形架构的核心增强。

### 全名 · 正式文档
**契约优先的双核心六边形架构**（Contract-First Dual-Core Hexagonal Architecture，缩写 CFDCHA）

全名在短名基础上补充了 "Contract-First"——强调 Layer 0 跨包契约层的地基地位，所有上层对接先定义 Protocol 再实现。

---

## Layer 编号约定

**数字越小越基础 / 越被依赖 / 变化越慢。Layer 0 = 地基。**

| Layer | 名称 | 物理目录 | 变化速率 | 铁律约束 |
|-------|------|---------|---------|---------|
| **4** | 产品消费层 | `apps/product_a/`、`frontend/` | 产品级（季度/年度） | 铁律不约束 |
| **3** | 适配器层 | `server/`、`agents/`、`interfaces/`、`infrastructure/`、`protocol/`、`adapters/`、`orchestrator/`、`planning/` | 技术栈级 | Rule 1-3 |
| **2** | 应用门面层 | `application/` | 业务流级 | Rule 4-6 |
| **1** | 领域核心层 | `domain/stable/`、`domain/dynamic/`、`domain/ports/`、`domain/entities/` | stable=季度, dynamic=周/日 | Rule 7-9 |
| **0** | 跨包契约层 | `contracts/`、`shared/` | 跨包级（最慢） | Rule 10（Core 不能反向依赖） |

依赖方向：`Layer 4 → 3 → 2 → 1 → 0`（单调递减）

---

## 1. 架构概览（契约优先的双核心六边形架构）

```
┌──────────────────────────────────────────────────────────────┐
│ Layer 4: 产品消费层 (apps/product_a/, frontend/)              │
│  最外层消费者，通过 HTTP 或 EnginePort Protocol 调用 Engine    │
└────────────────────────────────┬─────────────────────────────┘
                                 │
┌────────────────────────────────▼─────────────────────────────┐
│ Layer 3: 适配器层 (外围技术翻译)                               │
│                                                              │
│  【入站方向】 FastAPI REST / CLI / SSE Telemetry / Protocol   │
│  engine/src/agentportcore/engine/server/                     │
│  engine/src/agentportcore/engine/adapters/                   │
│                                                              │
│  【出站方向】 Postgres / LLM Gateway / EventBus / Sandbox     │
│  engine/src/agentportcore/engine/infrastructure/             │
│                                                              │
│  硬边界: 只 import application（use_cases）                    │
└────────────────────────────────┬─────────────────────────────┘
                                 │ CoreFacadePort / DynamicPortBundle (构造注入)
┌────────────────────────────────▼─────────────────────────────┐
│ Layer 2: 应用门面层 (统一编排入口)                              │
│  application/use_cases：双态编排 build_plan_tiered 收口       │
│  contracts/ports.py = Layer 2 ↔ Layer 1 唯一跨层契约         │
└────────────────────────────────┬─────────────────────────────┘
                                 │ CoreFacadePort / DynamicPortBundle (构造注入)
┌────────────────────────────────▼─────────────────────────────┐
│ Layer 1: 领域核心层 (最内，stable + dynamic 双核心)           │
│                                                              │
│  ┌─ Stable Core (季度/年度级变化) ──────────────────────┐    │
│  │  CoreFacadePort = 唯一对外 Facade                     │    │
│  │  ├── PermissionPort (RBAC)                           │    │
│  │  ├── QuotaPort (tokens + daily_calls + concurrency    │    │
│  │  │            + execution_time 多维度)                │    │
│  │  ├── ConsistencyPort (CAS Lease)                     │    │
│  │  ├── DataModelPort (CRUD + query)                    │    │
│  │  └── EngineServicePort (engine 路由)                 │    │
│  └───────────────────────────────────────────────────────┘    │
│                                                              │
│  ┌─ Dynamic Core (周/日/运行时级变化) ─────────────────┐    │
│  │  DynamicPortBundlePort = 统一端口包                   │    │
│  │  ├── PlanningPort (LangGraph Wave + checkpoint)       │    │
│  │  ├── CollaborationPort (加权共识 + 联邦路由)          │    │
│  │  ├── SemanticPort (复杂度驱动分解 L1-L4)              │    │
│  │  └── InterventionPort (L1规则→L2 LLM→L3人工 三层评估 │    │
│  │            + CircuitBreaker 半开状态机熔断)          │    │
│  │  ├── FusedComplexityJudge (启发式+LLM双轨分层)        │    │
│  │  ├── Replanner S1-S4 (switch/subgraph/rewrite/replan)│    │
│  │  ├── CapabilityGraph (运行时Agent能力图谱+心跳注册)   │    │
│  │  └── PlanMemory (pgvector+内存双后端向量检索)         │    │
│  └───────────────────────────────────────────────────────┘    │
└────────────────────────────────┬─────────────────────────────┘
                                 │ Domain 定义 Port Protocol
┌────────────────────────────────▼─────────────────────────────┐
│ Layer 0: 跨包契约层 (contracts/ + shared/)                    │
│  地基层，被所有层依赖，变化最慢。                               │
│  contracts/ports.py = 9 Port Group Protocol          │
│  contracts/collaboration.py  = CollaborationPort (旧兼容)    │
└──────────────────────────────────────────────────────────────┘
         │
         ▼
┌──────────────────────┐
│ ParadeDB pg18       │
│ (持久化 + CAS + 事件) │
└──────────────────────┘
```

## 2. 六边形架构内核（DCHA）

```
engine/src/agentportcore/engine/
├── adapters/                 # Layer 3 适配器层: 入站方向 (硬边界: 只 import application)
│   ├── fastapi_adapter.py    #   FastAPI REST: /v1/run, /v1/eval, /v1/data/* ...
│   └── __init__.py
├── application/              # Layer 2 应用门面层: 统一编排
│   ├── orchestrator.py       #   向后兼容 re-export
│   ├── run_service.py        #   RunApplicationService (21 port 老 DI — 渐进迁移)
│   ├── deps.py               #   单例桥接
│   ├── dag_executor.py       #   DagExecutor (LangGraph StateGraph 执行器)
│   └── use_cases/            #   Run orchestration flows
├── domain/                   # Layer 1 领域核心层: 稳定域 + 动态域 双核心
│   ├── stable/               # ★ 稳定域 (季度/年度级变化)
│   │   ├── ports/core_facade.py  #   6 Port Group Protocol
│   │   ├── ports/clock.py        #   时钟注入 (ClockPort)
│   │   └── services/core_facade_impl.py  #   CoreFacade 默认实现
│   ├── dynamic/              # ★ 动态域 (周/日/运行时级变化)
│   │   ├── ports/port_groups.py     #   4 Port Group Protocol
│   │   ├── services/port_group_impl.py  #   4 端口实现 + CircuitBreaker 半开状态机 (progressive_recovery)
│   │   ├── services/replanner.py   #   Replanner S1-S4 四策略重规划
│   │   ├── services/capability_graph.py  #   运行时Agent能力图谱 + 心跳注册 + 实例排名
│   │   ├── services/plan_memory.py  #   双后端 Plan 向量记忆 (pgvector 优先 / 内存降级)
│   │   ├── services/dag_plan_builder_v2.py  #   DagPlan 构建器 + PlanMemory 历史检索 refinement
│   │   └── services/deepagents_adapter.py  #   DeepAgents SDK v0.7.29 真集成: create_deep_agent + SubAgent + AsyncSubAgentMiddleware
│   ├── entities/             #   DagPlan / DagSession / Run / ContentBlock
│   ├── services/             #   DagPlanBuilder / FederationRouter(增强v2) / ComplexityEstimator / ...
│   └── value_objects/
├── orchestrator/             # Layer 3 编排运行时 — 仅保留被主路径复用的子模块（旧 unified_orchestrator 已下线）
│   ├── complexity_evaluator.py    #   ComplexityEvaluator 统一复杂度判定（主路径复用）
│   ├── security_gate.py          #   四层安全闸门（主路径复用）
│   ├── clarify.py                #   澄清对话（主路径复用）
│   ├── conflict_negotiation.py   #   资源冲突协商（主路径复用）
│   └── time_travel.py            #   时间旅行回溯
├── planning/                 # ★ Layer 3 规划管道 — 25+ 模块
│   ├── execution_service.py  llm_gateway.py  models.py
│   ├── preflight.py  validator.py  quality_gate.py
│   ├── plan_memory_service.py  task_decomposition.py  bounded_collaboration.py
│   └── ...
├── infrastructure/           # Layer 3 适配器层: 出站方向
│   ├── postgres/             #   CAS Lease / RunRepository / SQLAlchemy / Alembic
│   ├── event_bus/            #   PG LISTEN/NOTIFY 事件流
│   ├── langgraph/            #   LangGraph runtime 注册
│   ├── knowledge/            #   RAG 全管道
│   ├── llm_gateway/          #   多 Provider LLM 网关
│   ├── asyncio_scheduler/    #   自研 Asyncio 调度器
│   ├── checkpoint/           #   LangGraph AsyncPostgresSaver
│   ├── object_store/         #   本地/MinIO/S3 对象存储
│   ├── multimodal/           #   OCR / Vision / Image Gen
│   ├── observability/        #   OTel + Prometheus
│   ├── federation/           #   跨节点联邦
│   └── cache/ audit/ sandbox/ webhook/ embeddings/ rerankers/ document/ memory/ repo/ pg_listen/
├── protocol/                 # ★ Layer 3 协议暴露层 — AG-UI / A2A / MCP 三层协议栈
│   ├── mcp_server.py         #   MCP Server (Streamable HTTP / SSE / stdio)
│   ├── mcp_stdio.py          #   MCP 本地嵌入式 stdio 传输
│   ├── a2a.py                #   A2A Agent ↔ Agent Task 协议 + Agent Card
│   ├── a2a_trace.py          #   A2A 分布式追踪上下文
│   ├── ag_ui.py              #   AG-UI Agent ↔ User 事件流
│   └── protocol_aligner.py   #   协议对齐器
├── interfaces/               # Layer 3 适配器层: 驱动侧接口 (CLI + MCP Client)
├── server/                   #   FastAPI Control Plane
│   ├── routers/              #   14 个 API Router
│   └── startup/              #   启动编排
├── worker/                   #   Data Plane Worker
├── config/                   #   pydantic-settings 配置
├── sdk/                      #   Python SDK Client
└── architecture_boundary_checker.py  # 架构铁律静态检查器

contracts/ + shared/          # Layer 0 跨包契约层 (地基层)
```

### 依赖规则（硬边界 v2.0 — 十条铁律）

> 由 `architecture_boundary_checker.py` 在编译期静态验证，CI 门禁强制执行。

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

#### Adapter ↔ Core（Rule 1–3）

- **Rule 1**: Adapter/Agents 层禁止 `import domain.*.services.*` 内部实现
- **Rule 2**: 禁止从 `domain.dynamic` 顶层 re-export 中 import Service 类（`DagPlanBuilder`, `BoundedCollaborationOrchestrator` 等）
- **Rule 3**: 禁止从 `domain.stable` 顶层 re-export 中 import Service 类（`GovernanceEngine`, `TokenGovernor` 等）

#### Application ↔ Domain（Rule 4–6）

- **Rule 4**: Application 层禁止直接 `import domain.*.services.*` 内部实现
- **Rule 5/6**: 禁止从 domain 顶层 re-export Service 类。**唯一合法路径**：`application/deps.py` 工厂函数

#### Core 内部 stable/dynamic 隔离（Rule 7–9）

- **Rule 7**: stable 层禁止 import dynamic 层任何符号
- **Rule 8**: dynamic 层禁止 import stable 层 `services.*` 内部实现（只能通过 `CoreFacadePort` 间接访问）
- **Rule 9**: stable/dynamic 内部禁止 import `domain.services.*` 老顶层路径 — 必须分流到 `stable.services` 或 `dynamic.services`

#### Core ↔ Contracts（Rule 10）

- **Rule 10**: Core 内部禁止 import `contracts.llm/storage/auth/knowledge` 等基础设施模块
- ✅ 唯一豁免：`contracts.observability`（Prometheus 指标，横切关注点）

#### 合理豁免路径

| 路径 | 豁免原因 |
|------|----------|
| `server/startup/*.py` | Service 注册 bootstrap（set_logger 等） |
| `application/deps.py` | DI 工厂延迟 import（Application 层唯一 Service 访问入口） |
| `TYPE_CHECKING` 块 | 仅用于类型注解，不产生运行时依赖 |

#### Service 类分级表

| 层级 | 类型 | 示例 | 对外暴露 |
|------|------|------|----------|
| 🔴 Service 类 | Core 内部实现 | `DagPlanBuilder`, `GovernanceEngine` | ❌ 已从 `__all__` 移除 |
| 🟠 单例/枚举 | 迁移中临时放行 | `governance`, `RiskLevel` | ⚠️ 白名单放行（渐进式迁移到 Port） |
| 🟡 DTO/Enum | Adapter 层构造请求需要 | `BuildPlanInput`, `ComplexityLevel` | ✅ 保持公开 |
| 🟢 Port + 工厂 | 架构契约 | `PlanningPort`, `get_dynamic_bundle` | ✅ 保持公开 |

#### 跨层契约源（双层设计，非重复）

```
contracts/ports.py   ← Layer 2 → Layer 1 最小跨层契约（Application/Adapter 可见）
dynamic/ports/port_groups.py ← Core 内部完整接口（含 PlanState 等细粒度方法）
```

CircuitBreaker 状态持久化 / Quota 时钟注入：通过 ClockPort adapter 和 Redis fallback 解耦

---

## 3. 核心机制

### 3.1 CAS Lease 分布式抢占

PostgreSQL 原子更新实现分布式任务调度：

```sql
UPDATE run
SET status = 'running',
    lease_expires_at = NOW() + INTERVAL '30 seconds',
    owner_worker_id = $1
WHERE id = $2 AND status = 'queued'
```

受影响行数 = 1 → 抢占成功，worker 开始执行
受影响行数 = 0 → 被其他 worker 抢占，跳过

### 3.2 PG LISTEN/NOTIFY 事件流

```python
await conn.add_listener("run_events", handler)
await conn.execute("NOTIFY run_events, $1", payload_json)
```

- Run/DAG/Ingest 全链路事件广播
- 跨节点实时感知状态变化
- 零额外消息队列依赖

### 3.3 Kahn 拓扑排序 + Wave 并行

```python
def build_waves(dag: DagPlan) -> list[list[Node]]:
    indegree = {n.id: len(n.depends_on) for n in dag.nodes}
    waves = []
    while True:
        wave = [nid for nid, d in indegree.items() if d == 0]
        if not wave:
            break
        waves.append(wave)
        for nid in wave:
            for child in dag.children_of(nid):
                indegree[child] -= 1
    return waves
```

每个 wave 内节点完全并行，wave 间严格拓扑依赖。

### 3.4 BoundedCollaboration 加权共识

8 态状态机 + role_weights 角色权重 + 0.6 共识阈值：

| Role | Weight | 说明 |
|------|--------|------|
| validator | 0.4 | 最终校验者 |
| reviewer | 0.3 | 审查者 |
| proposer | 0.2 | 提案者 |
| observer | 0.1 | 观察者 |

### 3.5 UnifiedReconciler 统一恢复

定期扫描三类异常场景：

1. **CAS Lease 过期** → 重入队
2. **Checkpoint 中断** → 从断点恢复
3. **Ingest 队列卡壳** → 重新触发

### 3.6 RunApplicationService 依赖注入入口

```python
@dataclass
class RunApplicationService:
    run_repository: RunRepositoryPort | None = None
    llm_gateway: LLMGatewayPort | None = None
    event_bus: EventBusPort | None = None
    # ... 共 21 个 port 字段
    
    def ensure(self) -> "RunApplicationService":
        """桥接到 deps.py，渐进式迁移"""
```

- **推荐做法**：用构造注入或 `deps.ensure()` 自动桥接
- **渐进迁移**：老代码 `from deps import xxx` 仍可工作，但新代码应通过 Service 类获取

### 3.7 LangGraph 实际使用方式

当前 LangGraph (v1.2.16) 用于 **完整编排层 + Agent runtime 层**：

| LangGraph 组件 | 用途 |
|---------------|------|
| `StateGraph` + `Annotated` + reducer | **双态编排内核图**（外层 Workflow-Led 主骨架 + tier3 Swarm `StateGraph(SwarmState)`，含条件边） |
| `Command(goto=list[Send])` | execute_waves_node 并行任务调度 |
| `Send` | 动态派生子任务（支持深度嵌套子编排） |
| `AsyncPostgresSaver` + psycopg AsyncConnection | Checkpoint 持久化（从 `langgraph.checkpoint.postgres.aio` 导入，直构造） |
| `create_react_agent` | ChatbotAgent / SubAgent Agent Runtime 构建 |
| `CompiledStateGraph` | GraphRegistry 图注册中心缓存 |
| `InMemorySaver` / `InMemoryStore` | 开发/测试降级 |

**关键 LangGraph v1.2 API 要点**：
- `Command(goto=list[Send])`：不能直接 `return list[Send]`，必须用 Command 包装
- `Annotated[dict, _merge_dict]`：多节点并发写入同一 key 的 reducer 声明
- `Annotated[list, _list_extend]`：列表类型并行追加 reducer
- `Send` 构造：`Send(node_name, args)` 动态派发到任意节点

### 3.8 UnifiedOrchestrator 统一编排架构 (2026-11-04)

**单一入口，复杂度统一判定委托给 ComplexityEvaluator，内置 4 条路由**：

```
user_query
    │
    ▼
complexity_eval_node ──► ComplexityEvaluator.evaluate()
    │                        │
    │  level=L1              │ level=L2/L3/L4
    ▼                        ▼
direct_run_node         ┌── simple_plan_node (L2)
    │                   ├── planner_node → evaluate_node (L3)
    │                   └── deep_dispatch_node (L4)
    │                              │
    │                              ▼
    │                     build sub-UnifiedOrchestrator
    │                     (递归嵌套，最多 N 层)
    │                              │
    ▼                              ▼
  end_node ←──────────────── execute_waves_node → _execute_single_task (并行)
```

**4 条复杂度路由**：

| 路由 | 触发条件 | 执行路径 |
|------|----------|----------|
| L1 direct_run | subtask_count=1, needs_parallel=false | complexity_eval → direct_run → end |
| L2 simple_plan | subtask_count≤2, needs_parallel=false | complexity_eval → planner_simple → execute_waves → evaluate → end |
| L3 full_plan | subtask_count≥3 或 needs_parallel=true | complexity_eval → planner → execute_waves（多 wave 并行）→ evaluate → reflect（可选）→ end |
| L4 deep_dispatch | needs_deep_search=true | complexity_eval → deep_dispatch → **子 UnifiedOrchestrator 递归构建** → execute_waves → evaluate → end |

**OTel 全链路 Span 集成**：

```python
from contextlib import contextmanager

@contextmanager
def _tracer_span(name: str, state: dict | None = None):
    span = tracer.start_span(name)
    span.set_attribute("thread_id", state.get("thread_id") if state else None)
    span.set_attribute("complexity_level", state.get("complexity_level") if state else None)
    try:
        yield span
        span.set_status(Status.OK)
    except Exception as exc:
        span.set_status(Status.ERROR)
        span.record_exception(exc)
        raise
    finally:
        span.end()
```

所有 8 个核心节点均通过 `with _tracer_span(node_name, state):` 包裹，自动处理成功/异常场景。

**SSE 事件流节点名映射**：

| LangGraph 内部节点名 | 前端 Literal enum 事件类型 |
|----------------------|---------------------------|
| complexity_eval | complexity |
| planner / planner_simple | planner |
| execute_waves | task_start |
| _execute_single_task / direct_run | task_done |
| evaluate | evaluate |
| reflect | reflect |
| deep_dispatch | deep |

---

## 4. 协议栈

| 协议 | 版本 | 用途 |
|------|------|------|
| MCP | v1.30+ | Tool/Resource/Prompt 暴露 |
| A2A | latest | Agent 间任务协作 |
| AG-UI | draft | 前端 UI 事件流 |
| AAIF | - | 治理框架 |

### MCP SDK 适配

使用新版构造函数 handler 注册模式（废弃装饰器）：

```python
server = Server(
    "AgentPortCore",
    version="0.2.0",
)
server.request_handlers[ListToolsRequest] = list_tools_handler
server.request_handlers[CallToolRequest] = call_tool_handler
```

---

## 5. 部署架构

```
                    ┌──────────────┐
                    │  Nginx / LB  │
                    └──────┬───────┘
                           │
              ┌────────────┼────────────┐
              ▼            ▼            ▼
        ┌──────────┐ ┌──────────┐ ┌──────────┐
        │ API Node │ │ API Node │ │ API Node │
        │ (FastAPI)│ │ (FastAPI)│ │ (FastAPI)│
        └────┬─────┘ └────┬─────┘ └────┬─────┘
             │            │            │
        ┌────┴────────────┴────────────┴─────┐
        │         ParadeDB pg18              │
        │  ├── agentportcore schema (引擎表)       │
        │  ├── product_a schema (产品表)       │
        │  └── pgvector 兼容 / pg_search / pg_trgm    │
        └────┬────────────┬────────────┬─────┘
             │            │            │
        ┌────┴─────┐ ┌────┴─────┐ ┌────┴─────┐
        │ Worker 1 │ │ Worker 2 │ │ Worker N │
        │ (CAS 抢占)│ │ (CAS 抢占)│ │ (CAS 抢占)│
        └──────────┘ └──────────┘ └──────────┘
```

---

## 6. 技术栈（实际已安装版本）

| 域 | 选型 | 已安装版本 |
|----|------|-----------|
| 语言 | Python 3.13+ / TypeScript | Python 3.14 / TS 5.6.3 |
| 后端框架 | FastAPI + LangGraph + LangChain | FastAPI 0.115 / LangGraph 1.2.16 / LangChain 1.3 |
| 数据库 | ParadeDB pg18 | ParadeDB pg18 (内置 pgvector 兼容层 + pg_search) |
| ORM | SQLAlchemy 2.0 async | 2.0 |
| 包管理 | uv workspace (backend) / pnpm workspaces (frontend) | uv 最新 / pnpm 最新 |
| 异步 | asyncpg / httpx / sse-starlette | asyncpg 0.30 / httpx 0.27 |
| Agent SDK | MCP / A2A / Deep Agents v0.7.29 | MCP 1.30 / DeepAgents 0.7.29 (create_deep_agent + SubAgent + AsyncSubAgentMiddleware) |
| 可观测性 | OpenTelemetry / Prometheus | - |
| 前端 | Vue 3 + Element Plus + Pinia | Vue 3.5.13 |

## 7. 最近增强能力

### DeepAgents 真集成 (2026-10)
- `deepagents_adapter.py` 完全重写：调用 `create_deep_agent` 构建 LangGraph CompiledStateGraph
- 模型自动选择：从 Settings 中选 langchain 原生 provider 白名单 (openai/anthropic/...)
- AsyncSubAgent：标记 `async_remote: true` 的 agent 自动注册 `AsyncSubAgentMiddleware`，
  在远程 Agent Protocol 服务器上作为后台任务执行 (launch/check/update/cancel)
- 全链路 fallback：无 LLM 配置 / 超时 / SDK 异常 → LangGraph Wave 并行

### Swarm Handoff ACL (2026-10)
- `SwarmRouter` 新增 `HandoffPolicy`：allow/deny 白名单/黑名单
- 每 agent 注册时可指定 `handoff_policy`，运行时 ACL 校验 handoff 目标
- `is_handoff_allowed()` 公开 API，支持动态策略调整

### GraphRegistryBackend (2026-10)
- `GraphRegistry` 新增 `GraphRegistryBackend` 抽象：invalidate_key / invalidate_agent / invalidate_all
- 默认 `_InMemoryBackend` 空实现，多 worker 部署时注入 Redis/PG backend 同步失效通知
- `invalidate()` 改为 async，支持 (agent_id, context_hash) 双重粒度失效

### PgCheckpoint Janitor (已存在)
- `pg_backend.py` 内置 janitor 循环：TTL 过期淘汰 + 旧版本淘汰 + 软删除清理
- `start_janitor_loop()` 后台协程自动维护 checkpoint 表

### LLM 重规划 (已存在)
- `dag_exec.py` 中 `handle_node_failure_with_replan`：节点失败时调用 `llm_replan.py` 重新规划 DAG

### langgraph.json 部署清单
- 根目录 `langgraph.json`：LangGraph Platform 标准部署入口，指向 `GraphRegistry`

---

## 8. 重构核心能力

### 8.1 多 Agent 自主规划与 Workflow 整合架构

重构后采用 **双态编排（DualState Orch）**：外层 Workflow-Led 确定性主骨架 + 内层 DagPlan 内核。外层 `MainWorkflowBuilder`（`domain/dynamic/services/main_workflow.py`）构建确定性 `FlowDefinition` 骨架，主路径由 `MainSkeletonRunner`（`application/use_cases/main_skeleton_runner.py`）按骨架 `node_order` 驱动节点，自定义 Flow 端点由 `FlowRunUseCase`（`application/use_cases/flow_run.py`）驱动；内层 DagPlan 由 `build_plan_tiered` 四级阶梯生成，在 `execute` 节点按 source 分流委托 `execute_dag_with_replan`（tier1/2/4 固定模板/PlanMemory）或 `SwarmV20Agent`（tier3 动态自主态）运行。

#### 外层：确定性主骨架

主骨架为 `FlowDefinition`，主链路线性，approval 节点带条件分支，另有 `sla_monitor` 后台守护节点：

```
trigger → plan → security_gate → approval ──approved──→ execute → closure → end
                                            └─rejected/timeout─→ closure
```

| 骨架节点 | 类型 | 职责 |
|----------|------|------|
| `trigger` | START | 接收 RunInputPayload，初始化 Blackboard |
| `plan` | PLAN | 调用 Planner 生成内核 DagPlan |
| `security_gate` | SECURITY_GATE | 风险分级（LOW/MEDIUM/HIGH/CRITICAL），仅判风险不 interrupt |
| `approval` | APPROVAL | 人工审批闭环（LOW 自动通过 / MEDIUM 通知 / HIGH+ 阻塞） |
| `execute` | EXECUTE | 委托 `execute_dag_with_replan` 执行内核 DagPlan |
| `sla_monitor` | SLA | 后台守护节点，监控成本与延迟 |
| `closure` | CLOSURE | 合规闭环（审计 / 脱敏 / 资源释放 / 合规校验） |

节点处理器分布（主路径与自定义 Flow 共用合规节点，编排外壳各自独立）：
- `security_gate_node` / `approval_node` / `closure_node` → `domain/dynamic/services/workflow_nodes.py`（两条路径共用）
- 主路径 `trigger` / `plan` / `execute` handler → `application/use_cases/main_skeleton_runner.py`（`plan` 调用 `dag_plan.py::build_plan_tiered`，`execute` 委托 `dag_exec.py::execute_dag_with_replan`；节点业务逻辑复用 `run_executor` 已验证实现，仅替换调度外壳）
- 自定义 Flow 端点调度 → `application/use_cases/flow_run.py`（`FlowRunUseCase`，自带四层门禁 / 记忆固化 / `flow_*` 终态事件）

#### 内核：动态 DagPlan

内核 DagPlan 由 `plan` 节点通过 `build_plan_tiered` 阶梯生成：tier1 PlanMemory 质量加权复用（独立前置，命中即返回）→ tier2 固定 DAG 模板与 tier3 Swarm V20 **同级二选一、模板优先**（`_fixed_template_applicable` 判定模板是否对当前 complexity/sub_agents 生成非退化协作骨架，不适用且 Swarm 可用时走 Swarm 动态编排，`source="swarm_v20"`，此时 `plan=None` 由执行层按 source 分流）→ tier4 仅在 Swarm 不可用时强制模板保底。计划包含 `TaskSpec`（任务规格）和 `TaskPlan`（DAG 拓扑），执行时由 `execute_dag_with_replan` 按 Wave 级并行调度，失败时驱动 replan。

#### 领域模型

`domain/entities/flow.py` 定义：
- `FlowDefinition`：流程定义（nodes + edges + start_node_id + end_node_id + version + metadata）
- `FlowNode`：流程节点（node_id / node_type / scope / label / metadata / is_guardian）
- `FlowEdge`：流程边（source / target / condition）
- `FlowNodeType`：16 种节点类型枚举（START / END / AGENT / CODE / CONDITION / PARALLEL / LOOP / PLAN / SECURITY_GATE / APPROVAL / EXECUTE / SLA / CLOSURE / SUBFLOW 等）

支持子流程嵌套与运行时指标采集。

#### 运行时动态 ExecutionMode 重分类

`DynamicExecutionModeClassifier`（`domain/dynamic/services/dynamic_execution_mode.py`）在节点执行前根据以下信号动态重分类 ExecutionMode：
- 节点历史延迟（`node_latency_ms`）
- 节点错误计数（`node_error_count`）
- 模式切换计数（`node_mode_switch_count`）
- Blackboard 当前状态

支持 LLM 辅助决策（`enable_dynamic_mode_llm` 开关），每节点限频 3 次切换（`dynamic_mode_per_node_limit`），置信度阈值 `dynamic_mode_confidence_threshold`（默认 0.7）。

---

### 8.2 认知记忆分层架构

`CognitiveMemoryOrchestrator`（`agents/memory/orchestrator.py`）是记忆系统的统一入口，协调六层记忆的读写、检索、蒸馏与归档。

#### 六层记忆

| 层级 | 类型 | 职责 | 存储实现 |
|------|------|------|---------|
| **Core Memory** | 核心身份 | Agent 身份、偏好、长期目标 | `semantic_store.py`（`core_priority` 字段） |
| **Semantic Memory** | 语义事实 | 事实知识、领域概念（向量检索） | `semantic_store.py` |
| **Episodic Memory** | 情景事件 | 历史交互事件、决策上下文 | `episodic_store.py` |
| **Procedural Memory** | 程序技能 | 操作模式、技能序列、成功策略 | `procedural_store.py` |
| **Session Memory** | 会话上下文 | 当前会话的短期上下文 | `session_memory.py` |
| **Working Memory** | 推理黑板 | 单次推理的临时上下文（token 预算裁剪） | `working_memory.py` |

#### 生命周期钩子

```python
# 运行前：预检索相关记忆注入上下文（含投毒风险过滤）
pre_run_boost(query: str, uid: str | None) → {chunks, sources, total_entries}

# 运行后：蒸馏运行结果回写各层记忆
post_run_consolidation(run_id, run_output, run_context, agent_slug, uid)
```

记忆系统经 Port 协议解耦：契约 `MemoryOrchestrationPort` 位于 `domain/ports/memory_orchestration.py`，默认实现 `MemoryOrchestrationAdapter` 位于 `agents/memory/port_adapter.py`（全仓唯一允许直连 `agents.memory.orchestrator` 的位置），经 `application/deps.py` 注入为 `deps.memory_orchestration`。Application / Infrastructure 层一律通过该端口访问记忆能力，不再直接依赖 `agents.memory` 实现；旧 `application/use_cases/memory_service.py` 门面已删除。

#### 角色差异化策略

`AGENT_MEMORY_POLICY` 字典按 Agent 角色配置各层记忆的读写开关、检索优先级、token 预算：

| 角色 | semantic | episodic | procedural | working 预算 |
|------|----------|----------|------------|-------------|
| `planner` | ✅ 高优 | ✅ | ✅ | 高 |
| `executor` | ✅ | ✅ | ✅ 高优 | 高 |
| `coder` | ✅ | ✅ | ✅ 高优 | 高 |
| `analyst` | ✅ 高优 | ✅ | ✅ | 中 |
| `default` | ✅ | ✅ | ✅ | 中 |

策略在 `CognitiveMemoryOrchestrator.__init__` 中加载，按 `agent_slug` 匹配。

#### 质量与安全配套服务

| 服务 | 职责 | 文件 |
|------|------|------|
| `MemoryDistiller` | 运行后蒸馏，生成摘要条目回写 semantic/procedural | `distiller.py` |
| `MemoryDedupService` | 语义去重，避免记忆冗余 | `dedup_service.py` |
| `MemoryQualityService` | 记忆质量评分与衰减 | `quality_service.py` |
| `MemoryCritic` | 记忆写入前的内容审查 | `critic.py` |
| `PoisoningGuard` | 检索内容的投毒风险检测（`check_poisoning_risk`） | `poisoning_guard.py` |
| `MemoryAuditService` | 记忆操作审计日志 | `audit_service.py` |
| `WorkingMemoryCheckpointService` | Working Memory 断点恢复 | `checkpoint_service.py` |

#### Memory Tools

Agent 可通过工具直接操作记忆，由 `get_memory_tools()` 统一注册：
- `MemorySearchTool`：跨层记忆检索
- `MemoryUpdateTool`：记忆写入/更新
- `MemoryDiffTool`：记忆版本对比
- `MemoryTimeTravelTool`：记忆历史回溯

#### Working Memory 预算裁剪

`WorkingMemoryAssembler`（`working_memory.py`）按 token 预算对 Working Memory 条目进行优先级裁剪，确保单次推理上下文不超限。优先级由 `AGENT_MEMORY_POLICY` 中各角色的配置决定。

---

### 8.3 输入输出结构化契约

重构后所有跨边界数据均通过强类型模型（Pydantic BaseModel / dataclass）传递，替代松散 `dict[str, Any]`。

#### RunInputPayload — 统一输入负载

`domain/entities/run_input.py`（Pydantic BaseModel）：

```python
class RunInputPayload(BaseModel):
    message: str = ""                         # 用户原始消息
    agent_context: dict[str, Any] = {}        # Agent 上下文（角色、能力等）
    content_blocks: list[dict[str, Any]] = [] # 多模态内容块（dict 形式）
    multimodal_summary: str = ""              # 多模态摘要（供 LLM 快速理解）
```

提供 `from_dict(data: dict) -> RunInputPayload` 和 `to_dict() -> dict` 方法，支持与存储层的 dict 互转。另含 `query`、`plan_type` 便捷属性。

#### ContentBlock — 多模态内容块

`domain/entities/content_block.py`（dataclass）：

```python
@dataclass
class ContentBlock:
    type: str                          # text / image / audio / video / file
    storage_url: str | None = None     # 对象存储 URL
    mime: str | None = None            # MIME 类型
    text: str | None = None            # 文本内容
    metadata: dict | None = None       # 元数据
```

提供 `from_text(content)`、`image(storage_url, mime)` 工厂方法和 `to_dict()` 序列化。

#### TaskSpec / TaskPlan — 强类型规划模型

`planning/models.py`（Pydantic BaseModel，内置校验）：

```python
class TaskSpec(BaseModel):
    task_id: str                       # t1/t2/... (顶层) 或 a1/a2/... (并行分支)
    description: str                   # 可执行子任务描述 (2-500 字)
    agent_slug: str                    # 分配的 agent slug
    depends_on: list[str] = []         # 依赖的 task_ids
    can_parallel: bool = True          # 是否可与无依赖任务并行
    expected_output: str | None = None # 期望产出说明
    tool: str | None = None            # 调用的工具名（风险分级用）
    tool_args: dict[str, Any] | None = None

class TaskPlan(BaseModel):
    tasks: list[TaskSpec]              # 子任务列表（1-20 个）
    synthesis_task_id: str             # 综合/最终任务的 task_id
    reasoning: str                     # 规划逻辑说明 (<300 字)
```

内置 Pydantic 校验器：
- `unique_task_ids`：task_id 去重
- `depends_on_refs_exist`：依赖的 task_id 必须存在
- `no_cyclic_dependency`：循环依赖检测

#### Run 实体集成

`domain/entities/run.py` 中：
- `input_payload: dict[str, Any]` 存储原始输入 dict
- `Run.parsed_input` 属性将其解析为 `RunInputPayload`
- 输出字段：`output_preview: str`、`execution_history: list[dict]`、`manifest: dict`（含 content_blocks 等结构化输出）

这种设计兼顾存储灵活性（dict 持久化）与类型安全（运行时解析为强类型模型）。

---

## 多 Agent 融合执行模型 (ExecutionMode Fusion)

> 融合 Agent 方案: 主-子隔离(①) + 平级黑板(②) + 联邦(④) + Handoff(⑥) → 统一 ExecutionMode 抽象.
> 全部五种模式作为 DagNode 的可插拔执行策略，由 ExecutionModeAssigner 根据 AgentManifest 能力自动推荐.

### 新增 Domain Entities

| Entity | 文件 | 说明 |
|--------|------|------|
| `ExecutionMode` | `domain/entities/execution_mode.py` | 五模式枚举: ISOLATED / COLLABORATIVE / FEDERATED / HANDOFF / CONDITIONAL |
| `ExecutionModeConfig` | 同上 | 每种模式的默认约束(工具策略/并行度/sandbox 需求等) |
| `BaseContext` | `domain/entities/context.py` | 骨架配置 Schema, configurable() 装饰器支持 UI 驱动表单 |
| 共享可见性 (ShareScope) | `agents/instance_selector.py` (`_scope_priority`) + `infrastructure/postgres/permission_adapter.py` | AgentConfigInstance 可见范围, scope=private/group/tenant/public; group 主体数据源自 `group_members` (SCIM 同步或管理台 `/v1/iam/groups` CRUD 写入, 后者写 PG 后自动同步 SpiceDB 关系边), 适配器内部展开祖先链递归继承, 可见性统一经 PermissionPort 判定 (原 `domain/entities/share.py` 与 department 维度已下线); ABAC 约束经 `/v1/iam/abac/*` 接口运行时热管理 (OPA rego 策略 / off·log_only·enforce 模式 / 主体风险画像 / 资源密级) |
| `AgentConfigInstance` | `domain/entities/agent.py` | 骨架+配置覆盖+权限 = 用户级实例. 一个骨架派生多实例 |

### 增强现有 Entities

- **AgentManifest**: 新增 `context_schema_slug` / `default_config` / `supported_execution_modes` / `is_subagent_capable` 字段
- **DagNode**: 新增 `config_instance_id` / `execution_mode` / `execution_mode_config` / `input_mapping` / `output_key` / `verify_by` / `condition_expr` / `thread_id` 字段, 新增 `resolved_mode_config` 属性
- **DagSession**: 新增 `parent_run_id` / `node_thread_ids` / `replan_round` 字段, 新增 `all_waves_done()` 判断方法

### 新增 Domain Ports

| Port | 文件 | 说明 |
|------|------|------|
| `AgentConfigInstancePort` | `domain/ports/agent_config_instance.py` | 配置实例 CRUD + ACL 过滤 + 默认实例设置 + 乐观锁 (expected_version / AgentConfigVersionConflictError) |
| `AgentConfigService` | `application/use_cases/agent_config_service.py` | 配置实例 Use Case — create/get/list_visible/update_instance(expected_version)/delete_instance/set_default_instance/resolve_context |
| `QueuePort` | `domain/ports/queue.py` | 三种排队策略(enqueue/reject/steer) |
| `ContextRegistryPort` | `domain/ports/context_registry.py` | BaseContext 子类动态注册 |

### 新增 Domain Services

| Service | 文件 | 说明 |
|---------|------|------|
| `SubagentExecutor` | `domain/dynamic/services/subagent_executor.py` | ISOLATED 模式执行器, 确定性 child_thread_id(OCC 幂等) + 工具裁剪 + 禁止嵌套 |
| `ExecutionModeAssigner` | `domain/dynamic/services/dag_plan_builder_v2.py` | 根据 AgentManifest 能力自动为 DagNode 推荐 ExecutionMode |
| `DagPlanBuilderV2` | 同上 | 增强版 DAG 构建器, 集成 ExecutionMode 自动分配 + input/output 自动连线 |

### 新增 Application Layer

| Component | 文件 | 说明 |
|-----------|------|------|
| `AgentConfigService` | `application/use_cases/agent_config_service.py` | 配置实例管理 Use Case, 创建/解析/列表过滤 |

### 基础设施实现

| 实现 | 文件 | 说明 |
|------|------|------|
| `InMemoryAgentConfigInstanceRepo` | `infrastructure/repo/in_memory_agent_config_instance_repo.py` | 开发/测试/单机模式实现 |

### deps.py 工厂函数

| 工厂函数 | 返回类型 | 说明 |
|----------|----------|------|
| `get_subagent_executor()` | SubagentExecutor | ISOLATED 模式执行器 |
| `get_dag_plan_builder_v2()` | DagPlanBuilderV2 | 增强 DAG 构建器 |
| `get_context_registry()` | _InMemoryContextRegistry | BaseContext 注册表(单例) |
| `get_agent_config_instance_repo()` | InMemoryAgentConfigInstanceRepo | 配置实例仓库(单例) |
| `get_agent_config_service()` | AgentConfigService | 配置服务 Use Case |

### 融合方案核心设计原则

1. **五种模式统一抽象**: 所有 DagNode 都有 `execution_mode` 属性, 执行时按模式路由到不同 run_handler
2. **骨架-实例分离**: AgentManifest 是骨架, AgentConfigInstance 是用户级实例. 配置覆盖在 resolve_context 时合并
3. **OCC 幂等 child_thread_id**: SubagentExecutor.compute_child_thread_id(parent, node_id, tool_call_id) → SHA256 取前 24 位
4. **工具策略三种**: inherit(默认)/blocklist(默认屏蔽敏感工具)/allowlist(白名单)
5. **权限校验三元组**: (user_id, created_by_run_id, run_id) 防越权嵌套
6. **声明式 configurable()**: AgentManifest.default_config + AgentConfigInstance.config_overrides 合并生成最终 Context, 支持 role 过滤敏感字段

---

## 第二批落地组件 (2026-10-27 第二轮实施)

### 增强 Domain Ports

| Port | 文件 | 说明 |
|------|------|------|
| `SchedulerPort` (增强) | `domain/ports/scheduler.py` | submit_run 追加 queue_policy/thread_id/priority 参数, 融合 QueuePort 三种排队策略 |
| `ACLPort` (增强) | `domain/ports/acl.py` | 追加 check_instance_access() / filter_instances() — 与 SharePolicy 协作的实例级 ACL |

### 新增 Domain Services (第二批)

| Service | 文件 | 说明 |
|---------|------|------|
| `ConditionalExpressionEvaluator` | `domain/dynamic/services/conditional_expr_engine.py` | AST 白名单安全求值器, DagNode.condition_expr 专用 |
| `DagExecutorV2` | `domain/dynamic/services/dag_exec_v2.py` | 五种 ExecutionMode 路由的统一 DAG 执行引擎 |
| `HandOffSerializer` | `domain/dynamic/services/handoff_serializer.py` | HANDOFF 模式上下文序列化 (JSON 协议 + 幂等 handoff_id + schema_version=v1 向后兼容 + from_dict(strict=True) 版本不匹配抛异常) |
| `ExecutionModeValidator` | `domain/dynamic/services/execution_mode_validator.py` | AgentManifest.supported_execution_modes 合法性校验 (3 组互斥对: isolated↔federated, isolated↔handoff, collaborative↔federated) + validate_handoff() 运行时前驱校验 |
| context_examples | `domain/dynamic/services/context_examples.py` | DeepResearchContext / CodeReviewContext / DataAnalysisContext 内置 Schema 示例 |

### Blackboard 增强

| 方法 | 文件 | 说明 |
|------|------|------|
| export_for_isolated_node() | `domain/dynamic/services/blackboard.py` | ISOLATED 模式下父 Agent → 子 Agent 的 Blackboard 快照切片导出 (settings.blackboard_max_snapshot_bytes=1MB 默认值 (可通过 AGENTPORTCORE_BLACKBOARD_MAX_SNAPSHOT_BYTES 配置)) |
| import_from_isolated_node() | 同上 | ISOLATED 模式下子 Agent → 父 Agent 的 Blackboard 回写 (加 key_prefix 避免冲突) |

### 基础设施 (第二批)

> **统一可用性检测架构**: 所有 postgres repo 底层走 SQLAlchemy + `db_manager`, SQLite URL 天然可用;
> PG URL 若 socket 不通则 repo 内部 fallback 内存实现. 统一入口 `DatabaseManager.is_available(timeout=1.0)`
> 避免各 repo 重复实现 socket 探测 + SQLite 快速路径.
>
> **DatabaseManager 单例 + 环境变量优先级**: 通过 `__new__` 确保全局唯一 SQLAlchemy engine 实例, 避免测试间 engine 重建导致的状态污染;
> 环境变量优先级 `AGENTPORTCORE_DB_URL` > `AGENTPORTCORE_DATABASE_URL` > `DATABASE_URL` > Settings 默认值, `__init__` 内 `hasattr(self, '_engine')` guard 防止重复初始化.
> 生产环境通常不显式设置任何 AGENTPORTCORE_ 前缀变量
> **Schema 初始化双层架构** (ensure_initialized):
> 1. **Alembic upgrade head** (20 个 migration, head=t1u2v3w4x5y6) — 覆盖核心表 (sessions, knowledge_bases, tenants, plans, agent_config_instances, agent_memory_entries 等)
>    - 每个 migration 自带 pgvector / pg_search graceful fallback（扩展缺失时跳过，不阻断链）
>    - env.py 零业务导入，彻底隔离模块级副作用
> 2. **SQLAlchemy create_all()** — Alembic 后始终执行（幂等），补齐 28 张未被 Alembic 覆盖的表（messages, users, projects, conversations, agent_runs 等）
>    - create_all 前自动检测 pgvector 扩展缺失，将 Vector(dim) 列降级为 FLOAT ARRAY
>    - 生产环境推荐 ParadeDB pg18（原生含 pgvector + pg_search），降级仅在标准 Postgres 容器上触发

, 直接用 `DATABASE_URL`; 测试 fixture 同时设置三个 key 强制走 `sqlite+aiosqlite://` 内存数据库.

| 实现 | 文件 | 说明 |
|------|------|------|
| `PostgresAgentConfigInstanceRepo` | `infrastructure/postgres/agent_config_instance_repository.py` | 生产级持久化, 统一走 `DatabaseManager.is_available()` socket 探测 + 自动降级 InMemory, JSONB SharePolicy 序列化, OCC 乐观锁 |
| `AgentConfigInstance` DB Model | `infrastructure/postgres/models.py` | agent_config_instances 表, 带 tenant_id+owner_user_id 联合索引 |

### API Router

| Router | 文件 | 端点 |
|--------|------|------|
| `agent_config` | `server/routers/agent_config.py` | POST/GET/PUT/DELETE agent-configs + list-visible ACL 列表 + resolve-context |