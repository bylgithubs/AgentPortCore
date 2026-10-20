# AgentHexCore 架构文档

> 分布式多 Agent 编排平台 — 四层架构 + 六边形领域内核 + PostgreSQL 单库零额外依赖

---

## 1. 架构概览

```
┌─────────────────────────────────────────────────────────────────┐
│ Layer 4: Apps (产品)                                            │
│  product_a / product_b / admin_console (仅依赖 contracts)       │
├─────────────────────────────────────────────────────────────────┤
│ Layer 3: Orchestrator (Engine Facade — 向后兼容 re-export 层)   │
│  DagNode/Plan/Session → engine.entities                         │
│  DagPlanBuilder → engine.domain.services                        │
│  DagExecutor/Replanner/FederationRouter → engine.application/services │
│  BoundedCollaborationOrchestrator → engine.domain.services      │
├─────────────────────────────────────────────────────────────────┤
│ Layer 2: Engine (执行内核)                                      │
│  domain (六边形内核) + application (DI 入口 + use_cases)         │
│  CAS Lease / Run FSM / PG LISTEN/NOTIFY / LangGraph / Knowledge │
├─────────────────────────────────────────────────────────────────┤
│ Layer 1: Contracts + Shared (协议 + 基础管道)                    │
│  纯 Protocol 定义 + config/database/observability               │
└─────────────────────────────────────────────────────────────────┘
         │
         ▼
┌──────────────────────┐
│ PostgreSQL 16+       │
│ (持久化 + CAS + 事件) │
└──────────────────────┘
```

### 与 AgentOrch 的定位差异

| 维度 | AgentOrch | AgentHexCore |
|------|-----------|-----------|
| 架构 | 单体全栈 | 四层模块化（contracts→engine→orchestrator→apps） |
| 调度 | 单节点 asyncio | CAS Lease 分布式抢占 + PG 事件流 |
| 编排 | Agent-Flow 确定性流程 | DAG Wave 并行 + 加权共识协作 |
| 扩展 | 插件式 Tool | 联邦路由跨节点协作 |
| 测试 | pytest 单节点 | pytest + 自适应跳过 Postgres 依赖 |

---

## 2. 六边形架构内核

```
engine/src/agenthexcore/engine/
├── domain/                    # 纯领域层（零外部依赖 — 仅标准库 + typing）
│   ├── entities/              #   DagPlan / DagSession / Run / ContentBlock
│   ├── ports/                 #   LeaseManagerPort / RunRepositoryPort / EventBusPort (Protocol 定义)
│   ├── services/              #   DagPlanBuilder / BoundedCollaboration / UnifiedReconciler / Replanner / FederationRouter
│   ├── value_objects/
│   └── null_logger.py         #   默认空实现（ports 放 Protocol，默认实现放 domain 根）
├── application/
│   ├── run_service.py         #   RunApplicationService (推荐 DI 入口 — 21 port dataclass)
│   ├── runtime_config.py      #   RuntimeConfig singleton（从 domain/ports 移到此处）
│   ├── dag_executor.py        #   DagExecutor（从 orchestrator 迁回 engine）
│   ├── dag_session_adapter.py #   DagSessionPort 实现
│   ├── collaboration_adapter.py # CollaborationPort 实现
│   └── use_cases/             #   Run orchestration flows
├── infrastructure/            # 适配器层（实现 domain ports，可依赖三方库）
│   ├── postgres/              #   CAS Lease / RunRepository / SQLAlchemy
│   ├── event_bus/             #   PG LISTEN/NOTIFY 事件流
│   ├── knowledge/             #   RAG 全管道
│   ├── llm_gateway/           #   多 Provider LLM 网关
│   ├── langgraph/             #   GraphRegistry (LangGraph StateGraph 注册中心)
│   ├── federation/            #   联邦网关
│   ├── sandbox/               #   安全沙箱管理器
│   └── ...
├── server/                    # Control Plane (FastAPI)
└── worker/                    # Data Plane (CAS 抢占 + PG 事件消费)
```

### 依赖规则

1. **domain** → 零外部依赖（仅标准库 + typing）。禁止 import loguru / tenacity / pydantic 等三方库。RuntimeConfig singleton 已移至 application 层，domain 仅通过构造参数注入配置值
2. **domain.ports** → 仅 Protocol 定义（纯接口）。默认实现（如 NullLogger）放在 domain 根目录而非 ports 目录
3. **infrastructure** → 实现 `domain.ports`，可依赖三方库。禁止 import application 层
4. **application** → 编排 domain services + 持有 singleton runtime_config / RunApplicationService。依赖 domain，被 infrastructure 通过 ports 协议解耦
5. Layer4 apps → 仅依赖 `contracts.EnginePort`，禁止 import 引擎实现。orchestrator re-export façade 提供向后兼容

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
        │         PostgreSQL 16+              │
        │  ├── agenthexcore schema (引擎表)       │
        │  ├── product_a schema (产品表)       │
        │  └── pgvector / pg_bm25 / pg_trgm    │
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
| 数据库 | PostgreSQL 16 + pgvector | pgvector 0.3 |
| ORM | SQLAlchemy 2.0 async | 2.0 |
| 包管理 | uv workspace (backend) / pnpm workspaces (frontend) | uv 最新 / pnpm 最新 |
| 异步 | asyncpg / httpx / sse-starlette | asyncpg 0.30 / httpx 0.27 |
| Agent SDK | MCP / A2A / Deep Agents | MCP 1.30 |
| 可观测性 | OpenTelemetry / Prometheus | - |
| 前端 | Vue 3 + Element Plus + Pinia | Vue 3.5.13 |

> **Deep Agents**：pyproject.toml 中声明但代码层尚未集成，为预留多 Agent 联邦扩展能力