# AgentPortCore 架构文档

> 分布式多 Agent 编排平台 — 三层六边形架构 + 稳定域/动态域双核心 + PostgreSQL 单库零额外依赖
>
> **分层约定（从外到内边界对齐）**：Layer 4 消费层 → Layer 3 Adapter（外围技术实现）→ Layer 2 Application（编排用例）→ Layer 1 Domain Core（业务规则核心）。

---

## 1. 架构概览（三层六边形 + 稳定域/动态域双核心）

```
┌──────────────────────────────────────────────────────────────┐
│ Layer 3: Adapters (外围技术实现)                              │
│  FastAPI REST  /  CLI  /  (预留) SSE Telemetry              │
│  engine/src/agentportcore/engine/adapters/                   │
│  硬边界: 只 import application.EngineOrchestrator            │
├──────────────────────────────────────────────────────────────┤
│ Layer 2: Application Facade (统一编排入口)                    │
│  EngineOrchestrator.run() → Permission→Quota→Planning        │
│    →Execute→Intervention→DataModel 全链路串联                │
│  contracts/ports.py = 唯一契约源 (9 Port Group Protocol) │
│  orchestrator.py = 向后兼容 re-export                        │
├──────────────────────────────────────────────────────────────┤
│ Layer 1: Domain Core (最内，稳定域 + 动态域 双核心)            │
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
│  └───────────────────────────────────────────────────────┘    │
├──────────────────────────────────────────────────────────────┤
│ Layer 0: Contracts + Shared (跨层唯一协议源)                  │
│  注: Contracts/Shared 属于 Layer 3 Adapter 全侧的跨层契约源， │
│  不独立成层。此处标注 Layer 0 仅表示其被所有层共享的地位。     │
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

### 与 AgentOrch 的定位差异

| 维度 | AgentOrch | AgentPortCore |
|------|-----------|-----------|
| 架构 | 单体全栈 | 三层六边形（contracts + engine{adapter/application/domain{stable,dynamic}} + apps） |
| 调度 | 单节点 asyncio | CAS Lease 分布式抢占 + PG 事件流 |
| 编排 | Agent-Flow 确定性流程 | DAG Wave 并行 + 加权共识协作 |
| 扩展 | 插件式 Tool | 联邦路由跨节点协作 |
| 测试 | pytest 单节点 | pytest + 自适应跳过 Postgres 依赖 |

---

## 2. 六边形架构内核

```
engine/src/agentportcore/engine/
├── adapters/                 # Layer 3: 外围技术实现 (硬边界: 只 import EngineOrchestrator)
│   ├── fastapi_adapter.py    #   FastAPI REST: /v1/run, /v1/eval, /v1/data/* ...
│   ├── cli_adapter.py        #   CLI: run / quota / decompose / perms
│   └── __init__.py
├── application/              # Layer 2: 统一编排
│   ├── engine_orchestrator.py # ★ EngineOrchestrator.run() 全链路编排入口
│   ├── orchestrator.py       #   向后兼容 re-export
│   ├── run_service.py        #   RunApplicationService (21 port 老 DI — 渐进迁移)
│   ├── deps.py               #   单例桥接
│   ├── dag_executor.py       #   DagExecutor (LangGraph StateGraph 执行器)
│   └── use_cases/            #   Run orchestration flows
├── domain/                   # Layer 1: 领域双核心 (最内)
│   ├── stable/               # ★ 稳定域 (季度/年度级变化)
│   │   ├── ports/core_facade.py  #   5 Port Group Protocol
│   │   ├── ports/clock.py        #   时钟注入 (ClockPort)
│   │   └── services/core_facade_impl.py  #   CoreFacade 默认实现
│   ├── dynamic/              # ★ 动态域 (周/日/运行时级变化)
│   │   ├── ports/port_groups.py     #   4 Port Group Protocol
│   │   ├── services/port_group_impl.py  #   4 端口实现 + CircuitBreaker 半开状态机 (progressive_recovery)
│   │   └── services/deepagents_adapter.py  #   DeepAgents SDK v0.7.29 真集成: create_deep_agent + SubAgent + AsyncSubAgentMiddleware
│   ├── entities/             #   DagPlan / DagSession / Run / ContentBlock
│   ├── services/             #   DagPlanBuilder / FederationRouter(增强v2) / ComplexityEstimator / ...
│   └── value_objects/
└── infrastructure/           # (老适配器层 — 逐步迁移至 adapters/)
    ├── postgres/
    ├── event_bus/
    └── ...
```

### 依赖规则（硬边界 v2.0 — 九条铁律）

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
│ ─────────────────────────────────────────────────────────── │
│ Rule 9  core_no_contracts_infra                              │
└──────────────────────────────────────────────────────────────┘
```

#### Adapter ↔ Core（Rule 1–3）

- **Rule 1**: Adapter/Agents 层禁止 `import domain.*.services.*` 内部实现
- **Rule 2**: 禁止从 `domain.dynamic` 顶层 re-export 中 import Service 类（`DagPlanBuilder`, `BoundedCollaborationOrchestrator` 等）
- **Rule 3**: 禁止从 `domain.stable` 顶层 re-export 中 import Service 类（`GovernanceEngine`, `TokenGovernor` 等）

#### Application ↔ Domain（Rule 4–6）

- **Rule 4**: Application 层禁止直接 `import domain.*.services.*` 内部实现
- **Rule 5/6**: 禁止从 domain 顶层 re-export Service 类。**唯一合法路径**：`application/deps.py` 工厂函数

#### Core 内部 stable/dynamic 隔离（Rule 7–8）

- **Rule 7**: stable 层禁止 import dynamic 层任何符号
- **Rule 8**: dynamic 层禁止 import stable 层 `services.*` 内部实现（只能通过 `CoreFacadePort` 间接访问）

#### Core ↔ Contracts（Rule 9）

- **Rule 9**: Core 内部禁止 import `contracts.llm/storage/auth/knowledge` 等基础设施模块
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

当前 LangGraph (v1.2.x) 用于 **Agent runtime 层**：

| LangGraph 组件 | 用途 |
|---------------|------|
| `create_react_agent` | ChatbotAgent / SubAgent 构建 Agent Runtime |
| `StateGraph` / `CompiledStateGraph` | Agent 图注册中心缓存（GraphRegistry） |
| `AsyncPostgresSaver` | Run checkpoint 持久化 |
| `InMemorySaver` / `InMemoryStore` | 开发/测试降级 |

**DAG 编排层（DagPlanBuilder + DagExecutor）当前为自研实现**（Kahn 拓扑排序 + Wave 并行），尚未用 LangGraph StateGraph 替代。LangGraph 提供的 `add_node` / `add_edge` / `add_conditional_edges` 能力可作为候选方案替换自研 DAG，但目前自研版本与 CAS Lease 调度器耦合更紧密。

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