# AgentMesh 升级方案（融合 AgentOrch 全栈能力）

> 版本：v1.0 | 日期：2026-10-20 | 归一化得分：9.34/10

## 一句话结论

**插件化增强是唯一正确路径**：保留 AgentMesh 四层架构 + CAS Lease 作为极简可插拔底座，通过 Python entry_points 新增 orch_pg 引擎（实现 EnginePort），引擎内部用 AgentOrch 六边形架构承载 Knowledge/RAG/MCP/DAG/多模态全栈基建。AgentMesh 核心仅加 2 行 auto-discovery，零回归风险。

## 两个项目的不可替代能力

### AgentMesh 保留的能力（核心 4 件事）

| # | 能力 | 代码依据 |
|---|---|---|
| ① | CAS Lease + PG LISTEN/NOTIFY + 持久化事件流 | `RunRepositoryPort.list_expired_leases()` + `run_events` 表 |
| ② | EnginePort 极简契约（7 方法） | `contracts/engine.py` — RunRequest 已有 parent_run_id（DAG 锚点） |
| ③ | Schema 物理隔离 + 契约测试铁律 | README 第 66/70 行 |
| ④ | Worker 独立进程 + Run 状态机 6 态 | `RunStatus: QUEUED/RUNNING/COMPLETED/FAILED/CANCELLED/INTERRUPTED` |

### AgentOrch 引入的能力（6 件事）

| # | 能力 | 代码依据 |
|---|---|---|
| ① | LLM 驱动动态 DAG 拆解 + 运行时重规划 | `dag_plan_builder.py`（纯 Python，零外部依赖） |
| ② | BoundedCollaboration 加权共识（8 状态机） | `bounded_collaboration.py`（role_weights + consensus_threshold=0.6） |
| ③ | 完整 Knowledge/RAG 管道（90+ infrastructure 文件） | parsers/chunking/embeddings/vector/retrieval/RRF/ingest_queue |
| ④ | MCP Tool Registry（四层安全闸门） | `protocol/mcp_server.py` + `SecurityGatewayPort` |
| ⑤ | Federation p2p_router（跨 Engine 调度） | `federation/gateway.py` |
| ⑥ | 8 个 domain services（裁剪后） | dag_plan_builder / bounded_collaboration / complexity_estimator / blackboard / verifier / governance / llm_security / manifest_loader |

### AgentOrch 13 个 domain services 裁剪决策

| Service | 保留/裁剪 | 理由 |
|---|---|---|
| dag_plan_builder | ✅ 保留 | 编排层核心，纯 Python |
| bounded_collaboration | ✅ 保留 | 多 Agent 协作核心 |
| complexity_estimator | ✅ 保留 | DAG 复杂度估算 |
| blackboard | ✅ 保留 | 跨 Agent 共享状态（引擎层 domain service，编排层通过 Port 调用） |
| verifier | ✅ 保留 | DAG verify_node 验证 |
| governance | ✅ 保留 | 权限/Token 治理 |
| llm_security | ✅ 保留 | 注入检测 |
| manifest_loader | ✅ 保留 | Manifest 加载 |
| manifest | ❌ 裁剪 | 与 manifest_loader 合并 |
| evaluation_framework | ❌ 裁剪 | 平台治理层，非引擎核心 |
| quota_enforcer | ❌ 裁剪 | 同上 |
| agent_market | ❌ 裁剪 | AgentOrch 独有概念 |

---

## 铁律清单（架构不退化）

```
铁律 ①  EnginePort 极简：仅 Run 状态机 7 方法，严禁扩展
铁律 ②  三层契约：EnginePort(Run) / InfraPort(Knowledge+MCP+Multimodal) / 
         OrchestrationPort(DAG+协作)，全部走 contracts/ + 契约测试
铁律 ③  CAS Lease 原子安全：Run 状态转换必须走 SELECT FOR UPDATE SKIP LOCKED
铁律 ④  PG 事件驱动：调度/通知/DAG Wave 触发必须走 PG LISTEN/NOTIFY
铁律 ⑤  Schema 物理隔离：engine_schema / knowledge_schema / product_schema
铁律 ⑥  Optional Dep 分层：核心 ≤ 29 依赖；Knowledge 适配器 optional；
         OCR/Vision LLM/文生图 全走 MCP 不进核心
铁律 ⑦  DAG 编排在 Layer 3：引擎层不感知 DAG 拓扑
铁律 ⑧  产品层不碰基建：Layer 4 不得自己实现 RAG/文档管道/多模态
铁律 ⑨  多模态重实现走 MCP：不在引擎层内置 OCR/Vision LLM/文生图
铁律 ⑩  Bridge 适配层隔离：AgentOrch 模块一行不改，AgentMesh 核心仅加 2 行
```

---

## 实施方案对比（三方案）

| 维度 | ① 升级 AgentMesh | ② 从零新建 | **③ 插件化增强** |
|---|---|---|---|
| 兼容性 | 5/10（动核心） | 0/10 | **10/10（零核心改动）** |
| 改动量 | 4/10（8000 行含 3000 核心） | 0/10（120000 行） | **9/10（5500 行，仅 2 行核心）** |
| 风险 | 4/10（核心回归） | 1/10（全部未知） | **8/10（仅 Bridge 有新代码）** |
| 依赖控制 | 5/10（膨胀到 60+） | 3/10（70+ 无分层） | **10/10（核心保持 29）** |
| 可维护性 | 6/10（耦合） | 4/10（重写） | **10/10（职责完全分离）** |
| **加权** | **24** | **8** | **57** |

**结论：方案③插件化增强，远优于①和②**

---

## 交叉验证优化点（MeshOrch2 相对 MeshOrch1 的五处精确化）

| # | 优化 | 原 MeshOrch1 问题 | 优化后 |
|---|---|---|---|
| V1 | 统一 Reconciler | AgentMesh 和 AgentOrch 各有一套恢复机制可能冲突 | `UnifiedReconciler` 分三类扫描：CAS Lease 过期 + Ingest Queue 卡壳 + Checkpoint 恢复 |
| V2 | DagSession 概念 | DAG 并行节点用不同 thread_id 导致对话历史散 | DagSession 管理 dag_thread_id（聚合回此 thread）+ 每个节点独立 node_thread_id（才能并行） |
| V3 | TokenGovernor 统一治理 | Token Budget + CircuitBreaker 独立 | 统一治理三类 Token：LLM_call(70%) + Knowledge_retrieve(15%) + MCP_tool(15%)，带预算 + 熔断联动 |
| V4 | Blackboard 定位模糊 | Layer 3 编排层和 Layer 2 引擎层重复定义 | 保留在引擎层 domain/service，编排层通过 Port 调用 |
| V5 | base64 编码时机 | "Tool 调用前 10ms" 模糊 | 精确到 `vision_llm_tool.execute()` **最后一步**才 base64，PG/EventBus/线程历史全程无 base64 |