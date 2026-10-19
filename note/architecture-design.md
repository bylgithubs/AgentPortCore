# AgentMesh 升级方案 — 架构设计

## 五层架构总览

```
┌─────────────────────────────────────────────────────────────────────────────┐
│ Layer 1: contracts/          ← 唯一契约层（保留 AgentMesh 原 contracts 包）│
│                                                                             │
│   engine.py          EnginePort（Run 7 方法，极简，禁止扩展）               │
│   run.py             RunRequest（已有 parent_run_id 字段，DAG 锚点）        │
│                      + DagSession（新增） + RunStatus（6 态）               │
│   knowledge.py       KnowledgePort + IngestionPort（新增）                   │
│   orchestration.py   OrchestrationPort（新增）                              │
│   multimodal.py      MultimodalPort + ContentBlock（新增）                  │
│                                                                             │
│   ⚠️ 铁律：所有 Protocol 必须过 contracts/ 契约测试                         │
└─────────────────────────────────────────────────────────────────────────────┘
          │ 契约测试锁死
┌─────────────────────────────────────────────────────────────────────────────┐
│ Layer 2: engine/              ← 引擎内核（原 langgraph_pg + 新增 orch_pg）  │
│                                                                             │
│   ├── langgraph_pg/    ← 原极简引擎，完全不动                              │
│   ├── deepagents/      ← 原第二引擎，完全不动                              │
│   └── orch_pg/         ← 新增，实现 EnginePort 7 方法                      │
│       │                                                                     │
│       ├── domain/                                                           │
│       │   ports:         ~25 个 Protocol（Knowledge/RAG/MCP/Multimodal）    │
│       │   services:      8 个裁剪后 + UnifiedReconciler + TokenGovernor    │
│       │   entities:      Run / DagPlan / DagNode / AgentManifest / ContentBlock / DagSession │
│       │   value_objects:  ComplexityLevel / BoundedCollaborationConfig      │
│       │                                                                     │
│       ├── infrastructure/                                                   │
│       │   scheduler:       CAS Lease + PG LISTEN/NOTIFY（AgentMesh 继承）  │
│       │   run_repository:  AgentMesh RunRepository（含 parent_run_id）     │
│       │   event_bus:       run_events 表（承载 Blackboard 持久化）          │
│       │   checkpoint:      Delta Checkpoint（Run 内部，与 CAS Lease 不冲突）│
│       │   reconciler:      UnifiedReconciler（统一三类恢复扫描）            │
│       │   knowledge/       AgentOrch 完整管道（90+ 文件，adapter 模式）    │
│       │   mcp/             MCP Server + Tool Registry                      │
│       │   object_store/    MinIO + Local                                    │
│       │   token_governor/  TokenGovernor（统一三类 Token 治理）              │
│       │   observability:   OTEL + Prometheus + Audit + Token Budget        │
│       │                                                                     │
│       └── bridge/                                                           │
│           scheduler_bridge.py  AgentOrch SchedulerPort → AgentMesh CAS Lease │
│           run_repo_bridge.py   AgentOrch RunRepositoryPort → AgentMesh RunRepo│
│           checkpoint_bridge.py AgentOrch CheckpointStorePort → AgentMesh PG │
└─────────────────────────────────────────────────────────────────────────────┘
          │ EnginePort.create_run() + parent_run_id 串起父子 Run
┌─────────────────────────────────────────────────────────────────────────────┐
│ Layer 3: orchestrator/        ← 编排层（实体化 AgentMesh 预留的空 Layer 2）│
│                                                                             │
│   dag_executor.py           DagPlan → EnginePort 波次调度                   │
│                             用 DagSession 管理 thread 并行 + 聚合           │
│                             用 PG LISTEN/NOTIFY 监听 Run 完成触发下一波     │
│   collaboration_engine.py   BoundedCollaboration 8 状态机执行               │
│                             role_weights 加权投票 → Consensus Threshold     │
│   replanner.py              运行时 LLM 重规划                               │
│                             监听 Run FAILED → 换路径 → 重写 DagPlan         │
│   federation_router.py      p2p_router 跨 Engine 实例分发 DagPlan 节点      │
│                                                                             │
│   ❌ 不定义 Blackboard → 保留在 Layer 2 domain/services                     │
└─────────────────────────────────────────────────────────────────────────────┘
          │ Manifest 声明
┌─────────────────────────────────────────────────────────────────────────────┐
│ Layer 4: apps/                ← 产品层（减负 70%）                        │
│                                                                             │
│   ✅ Agent Manifest 定义（capabilities / knowledge_bases / mcp_servers）     │
│   ✅ 权限管理                                                                │
│   ✅ 业务 UI                                                                 │
│   ❌ RAG 实现（下沉引擎层）                                                  │
│   ❌ 文档管道实现（下沉引擎层）                                              │
│   ❌ 多模态重实现（走 MCP 生态）                                             │
│   ❌ Agent 间协作实现（下沉编排层）                                          │
└─────────────────────────────────────────────────────────────────────────────┘
          │ MCP 协议
┌─────────────────────────────────────────────────────────────────────────────┐
│ Layer 5: mcp_ecosystem/      ← 外置独立进程                              │
│                                                                             │
│   OCR:          RapidOCR / MinerU / PaddleOCR-VL                           │
│   Vision LLM:   GPT-4o / Claude Vision / Qwen-VL                            │
│   Image Gen:    Qwen-Image / DALL·E / Stable Diffusion                      │
│   Custom:       业务特定 MCP Server                                          │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 四大核心能力定位

### 1. 知识库 + 文档管道 + RAG（引擎层统一基建）

| 组件 | 角色 | 实现 | 精确边界 |
|---|---|---|---|
| **文档管道**<br>DocParser → Chunker → Embeddings → VectorStore | 引擎层内置基建 | AgentOrch Adapter 模式：<br>`DocParserPort` → pdf/docx/plain **内置**（契约稳定）<br>`DocParserPort` → image/audio **走 MCP**（契约不稳定）<br>`ChunkerPort` → recursive/semantic/parent_child **内置**<br>`EmbeddingsPort` → Adapter **内置**<br>`VectorStorePort` → pgvector **核心依赖** + qdrant/milvus **optional** | ✅ 有稳定契约的环节内置<br>❌ OCR 重实现不内置 |
| **RAG 检索** | 引擎层统一基建 | Dense + Sparse + Trigram + Graph + RRF 融合<br>Reranker Port（Adapter）<br>CircuitBreaker（与 TokenGovernor 联动） | 引擎层做检索，但**检索几个 chunk** 由 Manifest 声明 |
| **版本 + ACL** | 引擎层统一基建 | KBVersionPort + ACLAdapter | 引擎层统一管理 |
| **异步 Ingest** | 引擎层统一基建 | AgentOrch ingest_queue.py（双重恢复） | 引擎层自动处理 |

产品层声明示例（Agent Manifest）：
```yaml
slug: invoice-reader
knowledge_bases: ["inv_docs"]
embeddings: text-embedding-3-small        # 选型（产品声明）
chunking: recursive                        # 选型（产品声明）
rag_strategy: hybrid                      # 选型（产品声明）
reranker: bge-reranker-v2-m3              # 选型（产品声明）
```

### 2. 多模态（引擎层协议 + 存储，重实现走 MCP）

| 组件 | 角色 | 实现 |
|---|---|---|
| **ContentBlock 协议** | 引擎层消息格式 | `content: str \| list[ContentBlock]`<br>`ContentBlock(type, storage_url, mime)`<br>存在 `Message.extra_metadata.multimodal_content`（JSONB） |
| **ObjectStore** | 引擎层存储基建 | AgentOrch MinIO + Local |
| **OCR** | MCP Tool 外置 | DocParserPort 内置 image parser → 内部调 MCP Server |
| **Vision LLM** | MCP Tool 外置 | MCP Tool Registry 自动连接<br>Tool 内部：MinIO.get → **最后一步**才 base64 → 调 API |
| **文生图** | MCP Tool 外置 | 输出存 MinIO → 返回 minio:// URL |

base64 编码时机（精确版）：
```python
# infrastructure/mcp/tools/vision_llm_tool.py
async def execute(self, image_storage_url: str, prompt: str) -> str:
    image_bytes = await self.object_store.get(image_storage_url)
    # 可选：如果有公网 endpoint，直接传 URL
    if self.object_store.has_public_url:
        image_ref = {"url": self.object_store.get_public_url(image_storage_url)}
    else:
        # ③ 只有传给 Vision LLM API 的最后一步才 base64
        b64 = base64.b64encode(image_bytes).decode()
        image_ref = {"url": f"data:image/png;base64,{b64}"}
    messages = [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": image_ref}
    ]}]
    return await self.llm_gateway.chat(messages)
```

### 3. Agent Registry + 路由（引擎层统一治理）

```python
AgentManifest(
    slug="invoice-reader",
    capabilities=[AgentCapability.VISUAL_UNDERSTANDING],
    knowledge_bases=["inv_docs"],
    embeddings="text-embedding-3-small",
    chunking="recursive",
    rag_strategy="hybrid",
    reranker="bge-reranker-v2-m3",
    mcp_servers=["http://ocr-service:1234/mcp"],
    dag_complexity=ComplexityLevel.L2_MODERATE,
    max_collaborators=3,
    per_run_token_budget=100000,  # TokenGovernor 用
)
```

路由决策链：
```
用户输入 → MetaAgentRouter 扫 ContentBlock
  │
  ├─ 有 image → 只路由给 VISUAL_UNDERSTANDING Agent
  ├─ 声明了 knowledge_bases → Run 前自动 RAG 检索 → 注入 System Prompt
  └─ 声明了 mcp_servers → 引擎自动连接 + 挂 Tool 列表
```

### 4. 编排层执行链（用上一轮发现的 parent_run_id 锚点）

```
用户输入（复杂任务）
  │
  ▼ OrchestrationPort.build_dag(query, primary_agent)
  LLM 分析 → DagSession(dag_thread_id, DagPlan)
  DagPlan(waves=[["node_a"], ["node_b","node_c"], ["node_d"]], verify_node)
  │
  ▼ OrchestrationPort.execute_dag(dag_session)
  ────────────────────────────────
  Wave 0: node_a（无依赖）
    → EnginePort.create_run(
        agent_slug="data-collector",
        parent_run_id=None,
        conversation_thread_id=dag_session.node_thread_ids["node_a"]
      )
    → CAS Lease 抢占 → Worker 执行 → run_events COMPLETED → PG NOTIFY
  ────────────────────────────────
  Wave 1: node_b + node_c（依赖 node_a）
    → PG LISTEN 收到 node_a COMPLETED
    → 取 node_a RunResponse.execution_history 结果
    → EnginePort.create_run(..., parent_run_id=run_id_of_node_a,
        conversation_thread_id=dag_session.node_thread_ids["node_b"])
    → 两个并行（不同 thread_id 不互斥）
  ────────────────────────────────
  Wave 2: node_d + verify_node（依赖全部）
    → 同上
    → verify FAILED → OrchestrationPort.replan() → 换路径重跑
  ────────────────────────────────
  聚合:
    → BoundedCollaboration 8 状态机（如果多 Agent 协作）
    → Proposal → Debate → Consensus（role_weights 加权投票，threshold=0.6）
    → 最终结果写入 dag_session.dag_thread_id（聚合回 DAG thread）
  │
  ▼ 返回 DagResult(session=dag_session, final_output=result)
```

---

## DagSession 概念（优化 V2）

```python
# contracts/run.py 新增
@dataclass
class DagSession:
    dag_thread_id: str               # 整个 DAG 会话 ID（最终聚合回此 thread）
    dag_plan: DagPlan                # DagPlan 定义
    node_thread_ids: dict[str, str]  # node_id → 独立 thread_id（并行）
    status: str                      # dag_running / dag_completed / dag_failed
    created_at: datetime
```

**设计意图**：AgentMesh 原设计同一 thread_id 的 Run 串行执行（保证对话上下文），但 DAG 并行节点必须用不同 thread_id。DagSession 管理这层映射，最终所有结果聚合回 dag_thread_id 保持对话完整。

---

## CAS Lease vs Delta Checkpoint 关系（粒度不同，不冲突）

| 维度 | CAS Lease | Delta Checkpoint |
|---|---|---|
| 粒度 | **Run 级别** | **Run 内部 Step 级别** |
| 谁来做 | AgentMesh RunRepository | AgentOrch LangGraph Runner |
| 保证 | 同一 Run 只被一个 Worker 抢占 | Run 执行到 Step N → 崩溃后从 Step N 恢复 |
| 代码 | `SELECT FOR UPDATE SKIP LOCKED` | `pg_backend.py`（AgentOrch 继承） |

执行链：
```
CAS Lease 抢占 Run → Worker 执行 → LangGraph 每 N Step Delta Checkpoint
  → Worker 在 Step 5 崩溃 → CAS Lease 30s 超时 → Reconcile 扫到
  → 另一个 Worker 重新抢占同一 Run → 从 Delta Checkpoint Step 3 恢复
  → 同一 Run 不会被双执行（CAS Lease），也不会从头开始（Checkpoint）
```

---

## UnifiedReconciler（优化 V1）

```python
# domain/services/unified_reconciler.py
class UnifiedReconciler:
    """统一三类恢复扫描，消除两套 Reconcile 冲突"""
    
    async def run(self):
        # ① CAS Lease 原子安全（AgentMesh 继承）
        expired = await RunRepository.list_expired_leases(limit=100)
        for run in expired:
            await RunRepository.mark_terminal(run["run_id"], status="FAILED",
                error_type="lease_expired")
        
        # ② AgentOrch Ingest Queue 恢复
        stuck = await IngestQueue.list_stuck(limit=50)
        for task in stuck:
            await IngestQueue.retry(task["task_id"])
        
        # ③ Checkpoint 恢复
        interrupted = await RunRepository.list_interrupted_runs(limit=50)
        for run in interrupted:
            checkpoint = await CheckpointStore.get_latest(run["run_id"])
            await EnginePort.resume_run(run["run_id"], checkpoint_id=checkpoint["id"])
```

---

## TokenGovernor（优化 V3）

```python
# domain/services/token_governor.py
class TokenGovernor:
    """统一治理三类 Token 消耗"""
    
    CATEGORY_RATIOS = {
        "llm_call": 0.7,           # LLM 调用是大头
        "knowledge_retrieve": 0.15, # RAG 检索（Embeddings 也是 Token）
        "mcp_tool": 0.15,           # MCP Tool 调用（Vision LLM / OCR）
    }
    
    async def check_and_consume(self, run_id, category, estimated_tokens):
        # ① 检查总预算（Agent Manifest 声明 per_run_token_budget）
        # ② 检查分类预算（circuit breaker 联动）
        # ③ AuditLogger 记账
```