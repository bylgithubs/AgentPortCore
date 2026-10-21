# AgentHexCore 架构文档

> 分布式多 Agent 编排平台 — 三层六边形架构 + 稳定域/动态域双核心 + PostgreSQL 单库零额外依赖

---

## 1. 架构概览（三层六边形 + 稳定域/动态域双核心）

```
┌──────────────────────────────────────────────────────────────┐
│ Layer 1: Adapters (外部入口)                                 │
│  FastAPI REST  /  CLI  /  (预留) SSE Telemetry              │
│  engine/src/agenthexcore/engine/adapters/                   │
│  硬边界: 只 import application.EngineOrchestrator            │
├──────────────────────────────────────────────────────────────┤
│ Layer 2: Application Facade (统一编排入口)                    │
│  EngineOrchestrator.run() → Permission→Quota→Planning        │
│    →Execute→Intervention→DataModel 全链路串联                │
│  contracts/hexagon_ports.py = 唯一契约源 (9 Port Group Protocol) │
│  orchestrator.py = 向后兼容 re-export                        │
├──────────────────────────────────────────────────────────────┤
│ Layer 3: Domain Core (稳定域 + 动态域 双核心)                  │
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
│  contracts/hexagon_ports.py = 9 Port Group Protocol          │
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

| 维度 | AgentOrch | AgentHexCore |
|------|-----------|-----------|
| 架构 | 单体全栈 | 三层六边形（contracts + engine{adapter/application/domain{stable,dynamic}} + apps） |
| 调度 | 单节点 asyncio | CAS Lease 分布式抢占 + PG 事件流 |
| 编排 | Agent-Flow 确定性流程 | DAG Wave 并行 + 加权共识协作 |
| 扩展 | 插件式 Tool | 联邦路由跨节点协作 |
| 测试 | pytest 单节点 | pytest + 自适应跳过 Postgres 依赖 |

---

## 2. 六边形架构内核

```
engine/src/agenthexcore/engine/
├── adapters/                 # Layer 1: 外部入口 (硬边界: 只 import EngineOrchestrator)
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
├── domain/                   # Layer 3: 领域双核心
│   ├── stable/               # ★ 稳定域 (季度/年度级变化)
│   │   ├── ports/core_facade.py  #   5 Port Group Protocol
│   │   ├── ports/clock.py        #   时钟注入 (ClockPort)
│   │   └── services/core_facade_impl.py  #   CoreFacade 默认实现
│   ├── dynamic/              # ★ 动态域 (周/日/运行时级变化)
│   │   ├── ports/port_groups.py     #   4 Port Group Protocol
│   │   ├── services/port_group_impl.py  #   4 端口实现 + CircuitBreaker 半开状态机
│   │   └── services/deepagents_adapter.py  #   DeepAgents SDK 集成
│   ├── entities/             #   DagPlan / DagSession / Run / ContentBlock
│   ├── services/             #   DagPlanBuilder / FederationRouter(增强v2) / ComplexityEstimator / ...
│   └── value_objects/
└── infrastructure/           # (老适配器层 — 逐步迁移至 adapters/)
    ├── postgres/
    ├── event_bus/
    └── ...
```

### 依赖规则（硬边界）

1. **adapters** → 只 import `application.EngineOrchestrator` + `contracts.hexagon_ports`。**禁止**直连 domain/stable/services 或 domain/dynamic/services
2. **application** → 依赖 domain/stable.get_core_facade + domain/dynamic.get_dynamic_bundle。持有 EngineOrchestrator 是唯一编排入口
3. **domain.stable** → 季度/年度级变化。内部实现 CoreFacadePort 5 端口组，**禁止**依赖 dynamic
4. **domain.dynamic** → 周/日/运行时级变化。内部实现 DynamicPortBundlePort 4 端口组，通过 CoreFacadePort 间接访问稳定域
5. **contracts** → `hexagon_ports.py` = 9 Port Group Protocol 唯一契约源。Adapter + Application + Apps 只能依赖 contracts 层 Protocol
6. CircuitBreaker 状态持久化 / Quota 时钟注入：通过 ClockPort adapter 和 Redis fallback 解耦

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
    "AgentHexCore",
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
        │  ├── agenthexcore schema (引擎表)       │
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
| Agent SDK | MCP / A2A / Deep Agents | MCP 1.30 |
| 可观测性 | OpenTelemetry / Prometheus | - |
| 前端 | Vue 3 + Element Plus + Pinia | Vue 3.5.13 |

> **Deep Agents**：pyproject.toml 中声明但代码层尚未集成，为预留多 Agent 联邦扩展能力