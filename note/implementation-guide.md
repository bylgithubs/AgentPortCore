# AgentMesh 升级方案 — 实施指南（插件化增强）

## PyPI 包结构

```
agentmesh（核心包，保持 ≤29 依赖，零膨胀）
├── contracts/                    ← 原 AgentMesh contracts（+ 新增扩展 Protocol）
│   ├── engine.py                 ← EnginePort（原 7 方法，不动）
│   ├── run.py                    ← RunRequest + DagSession（新增）
│   ├── knowledge.py              ← KnowledgePort + IngestionPort（新增）
│   ├── orchestration.py          ← OrchestrationPort（新增）
│   └── multimodal.py             ← MultimodalPort + ContentBlock（新增）
├── engine/
│   ├── langgraph_pg/             ← 原极简引擎，不动
│   ├── deepagents/               ← 原第二引擎，不动
│   └── __init__.py               ← 仅加 2 行 auto-discovery
├── apps/                         ← 原产品层，不动
└── pyproject.toml                ← 核心依赖 ≤29，不动

agentorch-enhance（增强包，import agentmesh）
├── engine/orch_pg/               ← 实现 EnginePort 的新引擎
│   ├── domain/
│   │   ├── ports/                ← ~25 个 Protocol（AgentOrch 裁剪后）
│   │   ├── services/             ← 8 个裁剪后 + UnifiedReconciler + TokenGovernor
│   │   └── entities/             ← Run / DagPlan / DagNode / AgentManifest / ContentBlock / DagSession
│   ├── infrastructure/
│   │   ├── scheduler/            ← 直接 import AgentMesh CAS Lease
│   │   ├── run_repository/       ← 直接 import AgentMesh RunRepository
│   │   ├── event_bus/            ← run_events 表 + PG LISTEN
│   │   ├── checkpoint/           ← Delta Checkpoint（AgentOrch 继承）
│   │   ├── reconciler/           ← UnifiedReconciler（新增）
│   │   ├── knowledge/            ← AgentOrch 完整管道（90+ 文件）
│   │   ├── mcp/                  ← MCP Server + Tool Registry
│   │   ├── object_store/          ← MinIO + Local
│   │   ├── token_governor/       ← TokenGovernor（新增）
│   │   └── observability/        ← OTEL + Prometheus + Audit
│   └── bridge/
│       ├── scheduler_bridge.py   ← AgentOrch SchedulerPort → AgentMesh CAS Lease
│       ├── run_repo_bridge.py    ← AgentOrch RunRepositoryPort → AgentMesh RunRepo
│       └── checkpoint_bridge.py   ← AgentOrch CheckpointStorePort → AgentMesh PG
├── orchestrator/
│   ├── dag_executor.py           ← DagPlan → EnginePort 波次调度
│   ├── collaboration_engine.py   ← BoundedCollaboration 状态机
│   ├── replanner.py              ← 运行时重规划
│   └── federation_router.py      ← p2p_router 跨 Engine 分发
└── pyproject.toml
    [project.optional-dependencies]
    knowledge = ["langchain-openai>=0.2", "sentence-transformers>=3.0"]
    ocr = ["rapidocr>=3.0.0", "onnxruntime>=1.20.0"]
    docs = ["pypdf>=6.0", "python-docx>=1.1.2"]
    mcp = ["mcp-sdk>=1.0"]
    orchestrator = []  # 纯 Python，零依赖
    [project.entry-points."agentmesh.engines"]
    orch_pg = "agentorch_enhance.engine.orch_pg.adapter:OrchPgAdapter"
```

---

## AgentMesh 核心修改：仅 2 行 auto-discovery

```python
# agentmesh/engine/__init__.py（原有代码不动，仅加 entry_points 发现）
from typing import Protocol
import importlib.metadata

class EnginePort(Protocol):
    async def create_run(self, request: "RunRequest") -> "RunResponse": ...
    async def get_run(self, run_id: str) -> "RunResponse": ...
    async def cancel_run(self, run_id: str, reason: str | None = None) -> None: ...
    async def resume_run(self, run_id: str, checkpoint_id: str | None = None) -> "RunResponse": ...
    async def list_runs(self, thread_id: str, limit: int = 50) -> list["RunSummary"]: ...
    def stream_run(self, run_id: str, resume_from_seq: int | None = None) -> AsyncIterator["StreamEvent"]: ...
    async def health(self) -> "EngineHealth": ...

def get_engine(engine_slug: str) -> EnginePort:
    # ① 内置引擎（原有逻辑不动）
    if engine_slug == "langgraph_pg":
        from .langgraph_pg.adapter import LangGraphPgAdapter
        return LangGraphPgAdapter()
    elif engine_slug == "deepagents":
        from .deepagents.adapter import DeepAgentsAdapter
        return DeepAgentsAdapter()
    
    # ② 增强包引擎（仅加这 2 行，完全兼容原有代码）
    for ep in importlib.metadata.entry_points(group="agentmesh.engines"):
        if ep.name == engine_slug:
            return ep.load()()
    
    raise ValueError(f"Unknown engine: {engine_slug}. "
                     f"Run `pip install agentorch-enhance` for orch_pg engine.")
```

---

## Bridge 适配层（AgentOrch → AgentMesh CAS Lease）

AgentOrch 模块一行不改，通过 Bridge 适配 AgentMesh 的 CAS Lease 实现。

```python
# agentorch_enhance/engine/orch_pg/bridge/scheduler_bridge.py
"""把 AgentOrch SchedulerPort 桥接到 AgentMesh CAS Lease 实现"""

from agentmesh.engine.langgraph_pg.infrastructure.scheduler.cas_lease import CASLease
from agentmesh.engine.langgraph_pg.domain.ports.run_repository import RunRepositoryPort
from agentorch.domain.ports.scheduler import SchedulerPort  # AgentOrch Protocol
from agentorch.domain.ports.run_repository import RunRepositoryPort as AgentOrchRunRepoPort

class AgentMeshSchedulerBridge(SchedulerPort):
    """AgentOrch Scheduler 的实现，底层用 AgentMesh CAS Lease"""
    
    def __init__(self, cas_lease: CASLease, run_repo: RunRepositoryPort,
                 orch_run_repo: AgentOrchRunRepoPort):
        self.cas_lease = cas_lease
        self.run_repo = run_repo  # AgentMesh RunRepository（含 CAS Lease）
        self.orch_run_repo = orch_run_repo  # AgentOrch RunRepository（含 Message）
    
    async def submit_run(self, run_id: str, request) -> None:
        # ① 调用 AgentMesh CAS Lease 原子抢占（生产级实现，零重写）
        await self.cas_lease.try_acquire(run_id, worker_id=self._my_worker_id)
        # ② 标记 RUNNING
        await self.run_repo.mark_running(run_id, self._my_worker_id)
        # ③ 用 AgentOrch LangGraph Runner 执行
        #    执行过程中走 AgentOrch Delta Checkpoint
        #    结果写 AgentOrch RunRepository（含 Message）
    
    async def mark_completed(self, run_id: str, **kwargs) -> None:
        await self.run_repo.mark_terminal(run_id, status="COMPLETED")
        # 触发 run_events 表写入 + PG NOTIFY → 编排层监听

class AgentMeshRunRepoBridge(AgentOrchRunRepoPort):
    """AgentOrch RunRepository 的实现，桥接 AgentMesh + AgentOrch RunRepo"""
    
    def __init__(self, mesh_repo: RunRepositoryPort, orch_repo: AgentOrchRunRepoPort):
        self.mesh_repo = mesh_repo    # AgentMesh：Run 状态 + CAS Lease
        self.orch_repo = orch_repo    # AgentOrch：Message 对话历史
    
    # Run 状态操作 → 走 AgentMesh
    async def create_run(self, **kwargs):
        await self.mesh_repo.create_run(**kwargs)
    
    # Message 操作 → 走 AgentOrch
    async def save_message(self, run_id, role, content):
        await self.orch_repo.save_message(run_id, role, content)
```

---

## orch_pg 引擎 Adapter（实现 EnginePort）

```python
# agentorch_enhance/engine/orch_pg/adapter.py
"""orch_pg 引擎的对外入口，实现 AgentMesh EnginePort 的 7 个方法"""

from agentmesh.contracts.engine import EnginePort
from agentmesh.contracts.run import RunRequest, RunResponse, RunStatus

class OrchPgAdapter(EnginePort):
    """orch_pg 引擎对外适配器"""
    
    def __init__(self):
        self.cas_lease = CASLease()                    # AgentMesh 继承
        self.run_repo = AgentMeshRunRepository()       # AgentMesh 继承
        self.orch_run_repo = AgentOrchRunRepository()  # AgentOrch 继承
        self.bridge = AgentMeshSchedulerBridge(
            self.cas_lease, self.run_repo, self.orch_run_repo
        )
        self.langgraph_runner = AgentOrchLangGraphRunner()  # AgentOrch 继承
        self.dag_executor = DagExecutor()              # Layer 3 编排层
    
    async def create_run(self, request: RunRequest) -> RunResponse:
        # ① 如果是 DagSession 的一个节点（有 parent_run_id 或 dag_thread_id）
        if request.parent_run_id or request.conversation_thread_id.startswith("dag_"):
            # 走 Layer 3 编排层的 DagExecutor
            return await self.dag_executor.execute_node(request)
        
        # ② 普通单 Agent Run
        await self.bridge.submit_run(request.id, request)
        result = await self.langgraph_runner.execute(request)
        await self.bridge.mark_completed(request.id)
        return RunResponse(status=RunStatus.COMPLETED, ...)
    
    # get_run / cancel_run / resume_run / list_runs / stream_run / health
    # → 直接转发给 AgentMesh RunRepository / AgentOrch RunRepository
```

---

## 安装和配置

### 用户侧：按需安装

```bash
# 极简核心（仅 Run 状态机 + CAS Lease + 两个内置引擎，29 依赖）
pip install agentmesh

# 全功能核心（含 orch_pg 引擎 + Knowledge + MCP + DAG + 多模态）
pip install agentmesh[orch-enhance]

# 再加 OCR 能力（可选，15 个额外依赖）
pip install agentorch-enhance[ocr]
```

### Layer 4 产品层侧：零代码改动

产品层只需把 `engine_slug` 配置从 `"langgraph_pg"` 改成 `"orch_pg"`：

```python
# 产品层配置（HttpEngineClient 调用）
from agentmesh.apps.http_client import HttpEngineClient

client = HttpEngineClient(engine_slug="orch_pg")  # 原来：langgraph_pg
# 自动获得 Knowledge/RAG/MCP/DAG/多模态 全栈能力
# RunRequest.engine_slug 字段 AgentMesh 原生已有
resp = await client.create_run(RunRequest(
    agent_slug="invoice-reader",
    input={"query": "这张发票多少钱"},
    engine_slug="orch_pg",  # 关键切换
))
```

---

## SQL Schema 变更（AgentOrch Message 表并入 AgentMesh Run 表）

```sql
-- 在 AgentMesh 原 engine_schema 下新增 Message 表
-- AgentOrch 有 Message 表（对话历史），AgentMesh 只有 Run + Checkpoint
-- 合并后不破坏原有 Run 查询

CREATE TABLE IF NOT EXISTS engine_schema.messages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id UUID NOT NULL REFERENCES engine_schema.runs(id) ON DELETE CASCADE,
    role VARCHAR(20) NOT NULL,              -- user / assistant / system
    content TEXT NOT NULL,                  -- 纯文本内容
    multimodal_content JSONB DEFAULT '[]',  -- ContentBlock 数组（新增）
    created_at TIMESTAMPTZ DEFAULT NOW(),
    created_by VARCHAR(50) DEFAULT 'system'
);

CREATE INDEX IF NOT EXISTS idx_messages_run_id ON engine_schema.messages(run_id);
CREATE INDEX IF NOT EXISTS idx_messages_multimodal 
    ON engine_schema.messages USING gin (multimodal_content)
    WHERE multimodal_content IS NOT NULL AND multimodal_content != '[]';
```

---

## 分阶段实施路线图

| 阶段 | 内容 | 依赖 | 周期 |
|---|---|---|---|
| **P0** | contracts/ 扩展（5 个新 Protocol 文件） | AgentMesh 核心不动 | 1 周 |
| **P1** | Bridge 适配层 + orch_pg 引擎骨架 | AgentMesh CAS Lease + AgentOrch 裁剪后 ports | 2 周 |
| **P2** | AgentOrch Knowledge/MCP/ObjectStore 模块直接 import | Bridge 就绪 | 1 周（一行不改，目录引入） |
| **P3** | Layer 3 编排层（DagExecutor + CollaborationEngine + Replanner） | AgentOrch dag_plan_builder / bounded_collaboration 直接搬 | 2 周 |
| **P4** | UnifiedReconciler + TokenGovernor 统一治理 | 前三阶段就绪 | 1 周 |
| **P5** | DagSession + ContentBlock + MultimodalPort | RunRequest 有 parent_run_id | 1 周 |
| **P6** | 契约测试 + 集成测试 + 文档 | 全部就绪 | 2 周 |
| **总计** | | | **10 周** |

### 风险点优先级

| 风险 | 阶段 | 应对 |
|---|---|---|
| Bridge 适配层 Bug | P1 | Bridge 代码量 ≤1000 行，单元测试覆盖 |
| AgentOrch 模块 import 冲突 | P2 | Bridge 层统一 import + 别名，不直接改 AgentOrch 源码 |
| DagSession 与原 thread_id 语义冲突 | P3 | DagSession 是新增实体，不影响原有 thread_id 逻辑 |
| CAS Lease 与 Delta Checkpoint 边界 | P1 | 粒度不同（Run vs Step），单元测试覆盖崩溃恢复场景 |