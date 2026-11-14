# AgentPortCore CFDCHA v4 长期演进实施方案（Phase 25–32：LangGraph Pregel 融合 · A2A 标准对齐 · OTel 全链路 · 前端 V3）

> **文档定位**：承接 `20261030`（Phase 1–5）、`20261031-1`（Phase 6–10）、`20261031-2`（Phase 11–17 SupervisorLoop + BatchReplanner + TieredBlackboard + CausalGraph + DeltaCheckpoint）、`20261101-1`（Phase 18–24 SelfReflect + PlanCompiler + ManifestV2 + PlanTree + CostAware + 协议对齐）**全部已落地能力**，以 2026 年主流多 Agent 平台最新实践（LangGraph 2.0 Pregel Native Subgraph Compilation / CrewAI Crew+Flow Unified Runtime / AutoGen v0.4 Event-Driven Handoff Runtime / Linux Foundation A2A Protocol 1.0 / Anthropic MCP v1.0 正式版 / Temporal Durable Execution v1.2）为对标，完成 AgentPortCore 从「自研 Wave 执行器」→「LangGraph Pregel 原生驱动」→「跨节点 A2A Plan 分发联邦」→「全链路可观测」→「V3 可视化控制台」的第五阶段跃迁。
>
> **去重声明**：Phase 1–24 代码已全部落地（`contracts/ports.py`、`plan_compiler.py`、`batch_replanner.py`、`self_reflection.py`、`plan_tree.py`、`causal.py`、`tiered_blackboard.py`、`federation_circuit.py`、`dynamic_execution_mode.py`、`delta_store.py`、`a2a.py`、`mcp_server.py`、`protocol_aligner.py`、`chaos_and_cost.py`、`benchmark_harness.py` 均已存在）。本方案 **零重复 Phase 1–24 内容**，Phase 编号从 **25** 开始。所有改动均为增量式，**不破坏现有生产链路**，新 Settings 开关默认值全部为 False。
>
> **技术栈锁定**：后端 LangGraph ≥1.2（Pregel 引擎） + LangChain ≥0.3 + DeepAgents Adapter + Pydantic ≥2.8 + asyncpg + OpenTelemetry ≥1.28 + Redis（可选）+ granian（可选替代 uvicorn）；前端 TypeScript ≥5.6 + Vue 3.4+ + Pinia 2.2+ + Vite 6+ + Element Plus 2.8+ + AntV G6 5.x + D3.js 7.x + Playwright ≥1.64。后端优先级 > 前端，整体性 > 局部性。
>
> **设计原则重申**：
> 1. 后端 > 前端：后端每 Phase 完成骨架后再适配前端
> 2. 整体性 > 局部性：Phase 25 同时改造 DagExecutorV2 + PlannerAgent + PlanCompiler + FederationRouter，不做碎片化改动
> 3. 开关默认 False：所有新 Settings 开关默认 False，生产链路零行为变化
> 4. 增量式扩展：不修改 Phase 1-24 的已有代码结构，只追加新模块和新接口
> 5. 向后兼容：LangGraph Pregel 编译结果可 fallback 到原生 Wave 执行器（`enable_pregel_execution=False`）
> 6. 协议对齐优先于自定义：A2A 协议对齐 Linux Foundation 1.0 规范，不保留自定义 A2A 消息格式

---

## 零、基线盘点与去重矩阵

### 0.1 Phase 1–24 落地状态（全 ✅）

| Phase | 核心能力 | 状态 | 核心文件 |
|-------|---------|------|---------|
| 1 | 复杂度双轨判定 L1-L4 | ✅ | `complexity_estimator.py` |
| 2 | 三层 Agent 选择流水线 | ✅ | `dag_plan_builder_v2.py` |
| 3 | Replanner S1-S4 | ✅ | `replanner.py`（33K+） |
| 4 | 运行时能力图谱 | ✅ | `capability_graph.py` |
| 5 | PlanMemory + 质量感知 + Adaptation | ✅ | `plan_memory.py` |
| 6 | LLM Native Planner | ✅ | `llm_native_planner.py` |
| 7 | LLM Conditional 条件求值 | ✅ | `llm_conditional_evaluator.py` |
| 8 | Dynamic Node Append (S5 Expand) | ✅ | `dynamic_node_manager.py` |
| 9 | Meta-Cognition Wave 评估 | ✅ | `meta_cognition.py` |
| 10 | Federation Plan Coordination | ✅ | `federation_router.py` |
| 11 | **SupervisorLoop 循环规划** | ✅ | `planner_agent.py` |
| 12 | **BatchReplanner + DagPlanPatch** | ✅ | `batch_replanner.py` |
| 13 | **TieredBlackboard 分层黑板** | ✅ | `tiered_blackboard.py` |
| 14 | **FederationCircuit v2 Agent 粒度熔断** | ✅ | `federation_circuit.py` |
| 15 | **DynamicExecutionMode 运行时自适应** | ✅ | `dynamic_execution_mode.py` |
| 16 | **CausalGraph 因果图实体 + 循环检测** | ✅ | `causal.py` |
| 17 | **DeltaCheckpoint v2 Durable Execution** | ✅ | `delta_store.py` |
| 18 | **Self-Reflection Loop 双层决策** | ✅ | `self_reflection.py` |
| 19 | **Plan Compiler 四校验 + 三优化** | ✅ | `plan_compiler.py` |
| 20 | **AgentManifest V2 结构化能力契约** | ✅ | `agent.py` |
| 21 | **Capability-Aware Replanner + Direct Handoff** | ✅ | `capability_aware_replanner.py` |
| 22 | **Plan Tree 递归子计划嵌套 depth≤3** | ✅ | `plan_tree.py` |
| 23 | **生产级加固（Fault Injection + Cost-Aware + Replay Test）** | ✅ | `chaos_and_cost.py`, `benchmark_harness.py` |
| 24 | **可观测性与协议对齐（A2A/MCP/AG-UI/OTel Middleware）** | ✅ | `a2a.py`, `mcp_server.py`, `protocol_aligner.py`, `otel_middleware.py` |

### 0.2 本方案新增能力域（Phase 25–32）

| Phase | 能力域 | 对标平台 | 解决的核心问题 |
|-------|--------|---------|---------------|
| **25** | **LangGraph Pregel 原生执行融合** | LangGraph 1.2 StateGraph.compile() + Pregel 引擎 | 当前 DagExecutorV2 是自研 Wave 并行执行器，无法享受 LangGraph 原生 checkpoint/resume/subgraph compilation/streaming 能力，且与 PlanTree/SupervisorLoop 有重复编排逻辑 |
| **26** | **A2A 1.0 标准协议深度对齐 + Task Card 联邦 Plan 分发** | Linux Foundation Agent2Agent Protocol 1.0 + AutoGen v0.4 Event-Driven Federation | 当前 A2A 实现是自定义消息格式，与 LF A2A 1.0 标准有偏差；FederationRouter 只做 RPC 调用，无跨节点 Plan 级分发能力 |
| **27** | **PlanMemory → Reflection Database 深化** | LangSmith Dataset + CrewAI Memory Crew | 当前 PlanMemory 只存 plan query → dag_plan 向量检索，未利用 Wave 执行指标、Replanner 决策历史、MetaCognition/SelfReflection 信号，无法形成真正的"执行经验→规划优化"闭环 |
| **28** | **OTel 全链路追踪（Run→Wave→Node→Replanner→Reflection）** | OpenTelemetry Semantic Conventions + LangSmith Tracing | 当前 otel_middleware.py 只做 Agent 级 Span，event_bus 事件无 trace context 传递，SupervisorLoop 每轮迭代没有独立 Span，无法在 Jaeger/Grafana 中看到完整的规划-执行-反思时间线 |
| **29** | **Self-Reflection → Cognitive Reflection + Plan Mutation** | CrewAI Reflection Crew v2 + OpenAI Plan Reviewer | 当前 Self-Reflection 只生成决策信号（CONTINUE/REPLAN/ADAPT），无法直接产出 DagPlanPatch 修改 Plan 结构；反思信号写 Blackboard 但不直接影响 Plan 拓扑 |
| **30** | **统一 Replanner DagPlanPatch 原子操作（全链路 Patch 化）** | Temporal Workflow Patch + LangGraph Send() | 当前 Replanner S1-S4/S5 部分返回 DagPlanPatch、部分返回 DagPlan、部分直接 mutate DagPlan；Supervisor、BatchReplanner、DynamicNodeManager 各有独立 Plan 修改路径，存在并发安全隐患 |
| **31** | **前端 V3 可视化控制台（Plan Diff + Timeline + Live Blackboard Inspector）** | Dify Visual Canvas v2 + Coze Workflow 3.0 + LangSmith Playground | 前端缺乏 PlanTree 树形可视化、CausalGraph 因果边展示、SupervisorLoop 迭代 Timeline、Plan Diff（Before/After Replanner）对比、Live Blackboard Inspector、OTel Trace 嵌入 |
| **32** | **生产级集成与文档同步 + Bug 修复 + 性能回归** | Temporal Testing Framework v1.2 + LangSmith Eval Harness | Phase 1-24 累积的技术债需要清理：Settings 开关过多无优先级标记、部分 Phase 间边界模糊、缺少端到端回归测试、文档分散在多个 notes 中无统一索引 |

### 0.3 重复性冲突检测

| 候选能力 | 已有实现判定 | 结论 |
|---------|------------|------|
| LangGraph StateGraph | Phase 11 PlannerAgent SupervisorLoop 已用 StateGraph + while-loop | **P25 升级而非替代**：当前 StateGraph 只组织了 SupervisorLoop 的 while-loop 骨架，DagExecutorV2 仍是自研 Wave 执行。P25 把 Wave 执行层 **委托给 LangGraph Pregel 原生编译**（`StateGraph.compile()` → `CompiledStateGraph.invoke()`），两者协同而非替代。 |
| DagPlanPatch | Phase 12 BatchReplanner 已实现 DagPlanPatch + DagNodePatch | **P30 统一全链路**：BatchReplanner 已用 Patch，但 Replanner S1-S4/S5、DynamicNodeManager、PlanCompiler 优化仍有独立 Plan 修改路径。P30 将 **所有 Plan 修改统一为 DagPlanPatch 原子操作**，Supervisor 持有 DagPlan 唯一状态。 |
| A2A 协议 | Phase 24 `a2a.py` + `protocol_aligner.py` 已有实现 | **P26 标准对齐**：当前实现参考 A2A 但有自定义扩展（如自定义 MessageSchema）。P26 对齐 Linux Foundation A2A 1.0 规范（Task Card、Agent Card、JSON-RPC 2.0、SSE Streaming），保留自定义扩展但通过 `extensions` 字段隔离。 |
| PlanMemory | Phase 5 `plan_memory.py` 已实现向量检索 + 质量感知 | **P27 深化为 Reflection Database**：保留 PlanMemory 为检索层，新增 WaveExecutionStore + ReplannerHistory + ReflectionSignalStore 三层持久化，统一由 ReflectionDatabase 门面消费。 |
| OTel | Phase 24 `otel_middleware.py` 已有 Span 基础 | **P28 全链路**：otel_middleware 只覆盖 Agent 执行层。P28 扩展到 SupervisorLoop 每轮迭代、Wave 执行、Replanner 决策、PlanCompiler 编译、SelfReflection 反思——每个节点独立 Span，trace context 通过 event_bus 透传。 |
| Self-Reflection → Plan 修改 | Phase 18 `self_reflection.py` 只生成决策信号 | **P29 增量**：新增 `suggested_plan_patch: DagPlanPatch | None` 字段到 WaveReflection，反思层可以直接产出 Patch 修改 Plan 结构，Supervisor 消费反思时应用 Patch。 |
| Federation Plan 分发 | Phase 10 FederationRouter 只做 RPC 节点级调用 | **P26 Plan 级分发**：新增 FederationPlanDispatcher，支持将 Plan 的不同 wave 分发给不同远端 Engine，按 capability 匹配 + 负载均衡，通过 A2A Task Card 协议传递子计划。 |
| 前端 | Phase 1-24 前端组件已存在（Vue3 + Element Plus） | **P31 V3 升级**：保留现有组件，新增 PlanTree 树形画布、CausalGraph 拓扑画布、SupervisorLoop Timeline、Plan Diff 对比视图、Live Blackboard Inspector、OTel Trace 嵌入面板。 |

### 0.4 统一技术栈声明

后端（不可变）：
```
LangGraph ≥1.2       —— Pregel 引擎 + StateGraph.compile() 原生 Wave 执行 + Subgraph 编译合并
LangChain ≥0.3        —— LLM Gateway + Tool Chain + ChatModel
DeepAgents Adapter    —— 多模态 LLM 兜底路由（deepagents_adapter.py 已有）
Pydantic ≥2.8         —— Entity/Manifest/Schema 验证
asyncpg + PostgreSQL  —— 主存储 + pgvector + DeltaCheckpoint + OTel Trace 后端
Redis（可选）         —— Rate Limiting + 分布式熔断同步 + Federation Plan 分发队列
OpenTelemetry ≥1.28   —— 全链路 Trace + Metric + Log（otel_middleware.py 已有基础）
granian（可选替代）   —— ASGI Server（FastAPI），比 uvicorn 更快，Python 3.13 兼容
```

前端（不可变）：
```
TypeScript ≥5.6       —— 类型安全，API Schema 从后端 OpenAPI 自动生成（orval）
Vue 3.4+              —— Composition API + reactive，适配 SupervisorLoop 响应式状态
Pinia 2.2+            —— SupervisorStore + PlanTreeStore + BlackboardStore + ReplannerStore
Vite 6+               —— HMR + 构建 + Module Federation（微前端可选）
Element Plus 2.8+     —— UI 组件库（现有组件保留复用）
AntV G6 5.x           —— CausalGraph / PlanTree 可视化（轻量引入，tree/line/hierarchy 布局）
D3.js 7.x             —— SupervisorLoop Timeline（自定义时间线组件）
Playwright ≥1.64      —— E2E 测试
orval                 —— 从后端 OpenAPI 自动生成前端 TS 类型和 API 调用
```

---

## 一、总体架构演进：CFDCHA v3 → v4（Pregel 融合 + 标准协议 + 全链路可观测）

### 1.1 CFDCHA v3 回顾（已落地 Phase 1–24）

```
用户 Query
    │
    ▼
┌─────────────────────────────────────┐
│  NativeLLMPlanner (Phase 6)          │ 直接生成 JSON → PlannerOutput
└─────────────────┬───────────────────┘
                  │
                  ▼
┌─────────────────────────────────────┐
│  Plan Compiler (Phase 19)            │ 四校验 + 三优化 → CompiledPlan
└─────────────────┬───────────────────┘
                  │
                  ▼
┌─────────────────────────────────────────────────────────────┐
│  PlannerAgent SupervisorLoop (Phase 11) — LangGraph while-loop │
│  state_node → plan_node → exec_node → supervise_node          │
│                           ↓                                   │
│                    ★ reflect_node (Phase 18 SelfReflection)   │
│                           ↓                                   │
│                    REPLAN → BatchReplanner (P12)               │
│                    ADAPT → plan_node 重新规划 + REFLECTION_HINT │
│                    FINISH → finalize_node                     │
└─────────────────┬───────────────────────────────────────────┘
                  │
                  ▼
┌─────────────────────────────────────────────────────────────┐
│  DagExecutorV2 (P4/P7/P8) — 自研 Wave 并行执行器              │
│  + TieredBlackboard (P13) + Federation (P14) + DynamicMode (P15) │
│  + DeltaCheckpoint (P17) + DirectHandoff (P21) + PlanTree (P22) │
└─────────────────────────────────────────────────────────────┘
```

**v3 的核心矛盾**：DagExecutorV2 是自研 Wave 执行器，但 LangGraph 的 Pregel 引擎已经提供了更完善的执行能力（原生 checkpoint/resume、subgraph compilation、streaming token output、concurrent branch 管理）。AgentPortCore 在 SupervisorLoop 层面用了 LangGraph，但在 Wave 执行层面是"两套并行体系"——自研 Wave 执行 vs LangGraph Pregel。

### 1.2 CFDCHA v4（Phase 25–32 目标）

```
用户 Query
    │
    ▼
┌─────────────────────────────────────────────┐
│  Layer A: NativeLLMPlanner (Phase 6) — 不变  │
└─────────────────┬───────────────────────────┘
                  │ JSON PlannerOutput
                  ▼
┌─────────────────────────────────────────────────────────────┐
│  Layer B: Plan Compiler (Phase 19) — 深化 P25/P29/P30        │
│                                                                │
│  PlannerOutput → DagPlan → CausalGraph → 四校验 → 三优化      │
│  ★ P25: 追加 LangGraph Pregel 编译：CausalGraph → StateGraph  │
│  ★ P29: 追加 Cognitive Reflection 注入点                      │
│  ★ P30: 统一 DagPlanPatch 全链路修改                           │
│                                                                │
│  输出: CompiledPlan (含 langgraph_compiled: CompiledStateGraph)│
└─────────────────┬───────────────────────────────────────────┘
                  │ CompiledPlan
                  ▼
┌─────────────────────────────────────────────────────────────┐
│  Layer C: PlannerAgent SupervisorLoop (Phase 11) — 强化      │
│                                                                │
│  ┌─────────────────────────────────────────────────────────┐  │
│  │ state → plan → ★ exec_via_pregel → supervise → reflect │  │
│  │                        ↓                  ↓             │  │
│  │              REPLAN → BatchReplanner(P12)  ADAPT         │  │
│  │                       + DagPlanPatch(P30)               │  │
│  └─────────────────────────────────────────────────────────┘  │
│                                                                │
│  ★ P25: exec_via_pregel — 调用 CompiledStateGraph 原生 invoke  │
│  ★ P26: 支持 A2A Task Card 跨 Engine Wave 分发                 │
│  ★ P28: 每个迭代独立 OTel Span + trace context 透传            │
│  ★ P29: reflect_node 产出 DagPlanPatch + Reflection Signal   │
└─────────────────┬───────────────────────────────────────────┘
                  │
                  ▼
┌─────────────────────────────────────────────────────────────┐
│  Layer D: Pregel Execution Runtime (Phase 25 — 原生驱动)      │
│                                                                │
│  CompiledPlan.langgraph_compiled.invoke(compiled_state)        │
│  → 原生 Wave 并行 + LangGraph Checkpoint + Subgraph 合并       │
│  → Streaming token 输出 → SSE 直连前端                          │
│                                                                │
│  ★ P26: A2A Task Card 跨节点 Wave 路由 (FederationDispatcher)  │
│  ★ P27: 执行信号 → Reflection Database 持久化                  │
│  ★ P28: 每个 Node 独立 OTel Span + Replanner Span + Reflection │
└─────────────────┬───────────────────────────────────────────┘
                  │
                  ▼
┌─────────────────────────────────────────────────────────────┐
│  Layer E: 可观测性 + 协议对齐 + 前端 V3 (Phase 26/28/31/32)    │
│                                                                │
│  ★ P26: A2A 1.0 Standard + MCP v1.0 + AG-UI Streaming         │
│  ★ P27: Reflection Database (PlanMemory 深化)                  │
│  ★ P28: OTel Full Chain Trace → Jaeger/Grafana 嵌入前端        │
│  ★ P31: V3 可视化控制台 (PlanTree + CausalGraph + Timeline)    │
│  ★ P32: 集成 + Bug 修复 + 性能回归 + 文档统一                  │
└─────────────────────────────────────────────────────────────┘
```

### 1.3 核心实体演进总览

```
Phase 1-10:   DagNode / DagPlan / PlanStep
Phase 11-17:  DagPlanPatch / CausalGraph / PlannerAgentSupervisorState / RunDelta
Phase 18:     WaveReflection / ReflectionDecision
Phase 19:     CompiledPlan / PlanValidationReport / PlanOptimizationReport
Phase 20:     AgentManifestV2 / CapabilitySpec / AgentInputSchema / AgentOutputSchema
Phase 21:     CapabilityMatchResult / DirectHandoffRequest
Phase 22:     PlanTreeNode / PlanTree / PlanDeltaTree
Phase 23:     FaultScenario / PlanRegressionReport / WaveBudget
Phase 24:     PlanDiff / BenchmarkResult / A2AMessage / MCPServerSpec / AGUIEvent
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Phase 25:     PregelCompiledPlan / PregelExecutionContext / WaveStreamingResult
Phase 26:     A2ATaskCard / FederationPlanDispatcher / RemoteWaveRoute
Phase 27:     ReflectionDatabase / WaveExecutionRecord / ReplannerDecisionLog
Phase 28:     OTelTraceContext / SpanContext / TraceLink
Phase 29:     CognitiveReflection / ReflectionResult(含plan_patch)
Phase 30:     DagPlanPatchV2 (统一版) / PatchConflictResolver
Phase 31:     PlanTreeViewModel / CausalGraphViewModel / SupervisorTimelineViewModel
Phase 32:     IntegrationTestHarness / SettingsPriorityMatrix
```

### 1.4 新增 Settings 开关优先级矩阵

```
优先级 P0 —— 生产默认 False，开启后核心行为变化:
  enable_pregel_execution: False   (Phase 25)
  enable_a2a_standard: False       (Phase 26)
  enable_cognitive_reflection: False (Phase 29)
  enable_patch_unification: False  (Phase 30)

优先级 P1 —— 生产默认 False，增强型开关:
  enable_otel_full_chain: False    (Phase 28)
  enable_reflection_database: False (Phase 27)
  enable_federation_plan_dispatch: False (Phase 26)

优先级 P2 —— 生产默认 False，运维辅助:
  enable_v3_console: False         (Phase 31)
  enable_regression_test: False    (Phase 32)
```

---

## 二、Phase 25 — LangGraph Pregel 原生执行融合

### 2.1 问题诊断

当前执行链路存在 **两套并行体系**：

| 体系 | 覆盖范围 | 实现 | 优势 | 缺陷 |
|------|---------|------|------|------|
| LangGraph SupervisorLoop | 循环规划 + 监督决策 | `StateGraph` + `while-loop` | 原生 checkpoint、condition gate 管理 | Wave 执行层是占位符，内部调用 DagExecutorV2 |
| DagExecutorV2 | Wave 并行执行 | 自研 asyncio.gather + topological sort | 对 DagPlan/CausalGraph 完全控制 | 无原生 checkpoint/resume、无 streaming、subgraph 嵌套需手动处理、与 PlanTree 有重复拓扑计算 |

**核心缺陷**：
1. **重复编排逻辑**：SupervisorLoop 内部做一次 Wave 拓扑，DagExecutorV2 又做一次 Wave 拓扑 → 同一份 DagPlan 两次 wave 计算
2. **Checkpoint 分裂**：Phase 17 DeltaCheckpoint 存 Supervisor 循环状态，DagExecutorV2 的 Wave 状态用 Phase 13 TieredBlackboard 存 → 恢复时需要两套状态合并
3. **Streaming 断裂**：LangGraph 支持 `stream_mode=["tokens", "updates"]`，但 DagExecutorV2 返回的是完整 Wave 结果 → SSE 只能 wave 级别推送，无法做到 token 级别流式
4. **Subgraph 嵌套困难**：Phase 22 PlanTree 需要递归执行子计划，当前用手动 thread_id + DagExecutorV2 嵌套调用 → 无法利用 LangGraph 原生 Subgraph Compilation

### 2.2 架构设计

**核心决策**：将 **Wave 执行层委托给 LangGraph Pregel 引擎**，DagExecutorV2 保留为 fallback（`enable_pregel_execution=False`）。

```python
# domain/dynamic/services/plan_compiler.py — 追加 Pregel 编译方法

class PregelCompiledPlan(BaseModel):
    """Phase 25: Pregel 编译结果 — PlanCompiler 产出的 LangGraph 原生执行计划."""
    dag_plan: DagPlan
    causal_graph: CausalGraph | None = None
    compiled_state_graph: Any | None = None  # CompiledStateGraph
    execution_mode: Literal["pregel", "native"]  # pregel=LangGraph 原生, native=自研 DagExecutorV2
    node_executors: dict[str, str] = Field(default_factory=dict)  # node_id → executor_type (isolated/collaborative/federated/handoff/conditional)
    pregel_metadata: dict[str, Any] = Field(default_factory=dict)  # LangGraph 编译时附加的 metadata


class PlanCompiler:
    """Phase 19 + P25: 编译器 — 四校验 + 三优化 + ★ LangGraph Pregel 编译."""

    async def compile_to_pregel(
        self,
        dag_plan: DagPlan,
        *,
        manifest_map: dict[str, Any] | None = None,
        execution_strategy: str = "auto",  # auto/pregel/native
        ctx: dict[str, Any] | None = None,
    ) -> PregelCompiledPlan:
        """Phase 25: 将 DagPlan + CausalGraph 编译为 LangGraph StateGraph.

        编译链路:
        DagPlan/CausalGraph → StateGraph 节点注册 → 边注册 → ConditionGate 注册
        → compile() → CompiledStateGraph

        与 Phase 19 compile() 的关系:
        compile() → 四校验 + 三优化 → 返回 CompiledPlan (无 LangGraph 编译)
        compile_to_pregel() → 先调用 compile() → 再追加 Pregel 编译 → 返回 PregelCompiledPlan
        """
        ...

    def _build_state_graph(
        self,
        dag_plan: DagPlan,
        causal_graph: CausalGraph | None = None,
    ) -> Any:
        """Phase 25: DagPlan + CausalGraph → LangGraph StateGraph.

        节点注册:
          - 每个 DagNode 注册为 StateGraph.add_node(node.node_id, executor)
          - executor 根据 DagNode.execution_mode 决定:
            ISOLATED       → self._exec_isolated(node)
            COLLABORATIVE  → self._exec_collaborative(node)
            FEDERATED      → self._exec_federated(node)
            HANDOFF        → self._exec_handoff(node)
            CONDITIONAL    → self._exec_conditional(node)

        边注册 (causal_graph.causal_edges):
          - depends_on      → builder.add_edge(from, to)
          - causes          → builder.add_edge(from, to)  [同 depends_on 处理]
          - conditional_loop → builder.add_conditional_edges(from, loop_gate, {True: to, False: supervisor})
          - fallback        → builder.add_conditional_edges(from, fallback_gate, {True: to, False: next})
        """
        ...
```

### 2.3 PlannerAgentSupervisorState 扩展

```python
# domain/entities/supervisor.py — 追加

class PlannerAgentSupervisorState(TypedDict, total=False):
    # Phase 11 已有字段 ...

    # ★ Phase 25 新增
    compiled_pregel_plan: PregelCompiledPlan | None
    pregel_stream_state: dict[str, Any] | None  # LangGraph streaming state
    current_pregel_checkpoint: Any | None  # LangGraph checkpoint state dict
```

### 2.4 Pregel 执行器实现

```python
# domain/dynamic/services/pregel_executor.py — ★ 新增 (约 300 行)

class PregelExecutor:
    """Phase 25: LangGraph Pregel 原生 Wave 执行器.

    与 DagExecutorV2 的关系:
    - enable_pregel_execution=True → 走本执行器 (LangGraph 原生)
    - enable_pregel_execution=False → fallback 到 DagExecutorV2 (Phase 4 保留)
    - 两者共享 TieredBlackboard 接口 + DeltaCheckpoint 接口

    流式能力:
    - LangGraph stream_mode=["updates", "tokens"]
    - 每个 Node 执行的 token 流通过 event_bus → SSE 直连前端
    - Wave 完成时发送 wave_complete 事件 (含 WaveStepResult 结构)
    """

    async def execute_compiled(
        self,
        compiled: PregelCompiledPlan,
        *,
        supervisor_state: PlannerAgentSupervisorState,
        blackboard: TieredBlackboard | None = None,
        checkpoint_manager: Any | None = None,
        cancel_checker: Any | None = None,
        ctx: dict[str, Any] | None = None,
    ) -> PregelExecutionResult:
        """Phase 25: 执行 PregelCompiledPlan.

        流程:
        1. 构建 initial_state (从 supervisor_state + blackboard 组装)
        2. 调用 compiled.compiled_state_graph.stream(initial_state, stream_mode=["updates", "tokens"])
        3. 迭代 stream:
           - tokens 事件 → event_bus.publish("node_token_stream", ...)
           - updates 事件 → 解析为 WaveStepResult → blackboard.put (TieredBlackboard 自动 merge)
        4. 执行完成 → 构建 PregelExecutionResult
        5. 保存 checkpoint (LangGraph native_checkpointer 或 Phase 17 DeltaCheckpoint)
        """
        ...

    async def resume_from_checkpoint(
        self,
        compiled: PregelCompiledPlan,
        checkpoint_state: dict[str, Any],
        *,
        supervisor_state: PlannerAgentSupervisorState,
        blackboard: TieredBlackboard | None = None,
    ) -> PregelExecutionResult:
        """Phase 25: 从 checkpoint 恢复执行.

        LangGraph 原生支持: compiled_state_graph.invoke(input, config={"configurable": {"thread_id": thread_id}})
        checkpoint 恢复由 LangGraph 自动处理。
        这里主要做 TieredBlackboard 状态同步 + OTel span 恢复。
        """
        ...
```

### 2.5 与 SupervisorLoop 集成改造

```python
# planner_agent.py — _exec_node 改造

async def _exec_node(self, state: PlannerAgentSupervisorState) -> dict[str, Any]:
    # Phase 25: 检查是否启用 Pregel 执行
    if get_settings().enable_pregel_execution:
        if state.get("compiled_pregel_plan") is None:
            # 首次: PlanCompiler 编译 DagPlan → PregelCompiledPlan
            state["compiled_pregel_plan"] = await self._plan_compiler.compile_to_pregel(
                state["dag_plan"],
                manifest_map=state.get("manifest_map"),
                ctx=state.get("ctx"),
            )

        # Phase 25: 调用 PregelExecutor
        pregel_result = await self._pregel_executor.execute_compiled(
            compiled=state["compiled_pregel_plan"],
            supervisor_state=state,
            blackboard=state.get("blackboard"),
            ctx=state.get("ctx"),
        )

        # Phase 25: 转换为 SupervisorLoop 消费的统一格式
        return {
            "execution_results": pregel_result.node_results,
            "failed_nodes": pregel_result.failed_nodes,
            "current_wave_index": pregel_result.next_wave_index,
        }
    else:
        # Phase 11 fallback: 原有 DagExecutorV2 路径保持不变
        ...
```

### 2.6 Settings 新开关

```python
# engine/config/settings.py — 追加 Phase 25 段

# ── Phase 25: LangGraph Pregel Native Execution ──────────────────
enable_pregel_execution: bool = Field(
    default=False,
    description="Phase 25: 启用 LangGraph Pregel 原生 Wave 执行（默认 False, fallback 到 DagExecutorV2）",
)
pregel_stream_tokens: bool = Field(
    default=False,
    description="Phase 25: Pregel 执行时启用 token 级流式输出（默认 False, 减少 event_bus 压力）",
)
pregel_checkpoint_mode: Literal["langgraph_native", "delta_v2"] = Field(
    default="delta_v2",
    description="Phase 25: Pregel 执行时使用的 checkpoint 模式。langgraph_native=LangGraph 内置, delta_v2=Phase 17 DeltaCheckpoint",
)
pregel_subgraph_merge_enabled: bool = Field(
    default=True,
    description="Phase 25: PlanTree 子计划是否编译为 LangGraph Subgraph 并自动合并",
)
```

### 2.7 新增/修改文件清单

| 文件 | 类型 | 行数增量 |
|------|------|---------|
| `domain/dynamic/services/pregel_executor.py` | **新增** | ≈300 |
| `domain/dynamic/services/plan_compiler.py` | 追加 `compile_to_pregel()` | ≈200 |
| `domain/entities/supervisor.py` | 追加 `compiled_pregel_plan` 字段 | ≈30 |
| `domain/entities/causal.py` | 追加 `to_state_graph_builder()` | ≈100 |
| `domain/dynamic/services/planner_agent.py` | 改造 `_exec_node` 支持 Pregel 路径 | ≈80 |
| `domain/dynamic/services/dag_exec_v2.py` | 标记为 fallback，加 deprecation warning | ≈20 |
| `config/settings.py` | 追加 Phase 25 开关 | ≈20 |

### 2.8 前端适配

| 组件 | 改造 |
|------|------|
| `DynamicOrchestration.vue` | 追加 "Pregel 引擎" 标记 badge，Wave 进度从 LangGraph stream events 驱动 |
| `PlannerReasoning.vue` | 追加 token 级流式输出面板（当 `pregel_stream_tokens=True` 时） |
| 新增 `PregelExecutionPanel.vue` | 展示 LangGraph stream events 时间线（updates/tokens/checkpoints）|

---

## 三、Phase 26 — A2A 1.0 标准协议深度对齐 + FederationPlanDispatcher

### 3.1 问题诊断

Phase 24 已实现 `a2a.py` + `protocol_aligner.py`，但与 Linux Foundation A2A Protocol 1.0 规范存在以下偏差：

| 维度 | 当前实现 | A2A 1.0 标准 | 影响 |
|------|---------|-------------|------|
| 消息格式 | 自定义 `A2AMessage` schema | JSON-RPC 2.0 + Task Card Model | 无法与其他 A2A Agent 互通 |
| 发现协议 | FederationRegistry RPC | Agent Card HTTP discovery (`/.well-known/agent.json`) | 无法自动发现外部 A2A Agent |
| 流式 | 内部 SSE | SSE + JSON-RPC 2.0 streaming | 不兼容标准 A2A 客户端 |
| 状态机 | 自定义 `TaskState` | `submitted→working→completed/failed/canceled` + artifacts | 状态语义不统一 |
| 联邦分发 | FederationRouter 节点级 RPC | Plan 级 Task Card 分发 | 无法做 Wave 级跨节点调度 |

### 3.2 架构设计

```python
# protocol/a2a_standard.py — ★ 新增 LF A2A 1.0 标准实现 (约 500 行)
# 保留原有 a2a.py 作为兼容层, 通过 settings.enable_a2a_standard 切换

class A2ATaskCard(BaseModel):
    """A2A 1.0 Task Card — 标准任务模型."""
    id: str                                          # 全局唯一
    status: Literal["submitted", "working", "completed", "failed", "canceled"]
    description: str
    input: A2AInput
    output: A2AOutput | None = None
    artifacts: list[A2AArtifact] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: float
    updated_at: float
    difficulty: int = 5                               # 1-10 难度等级
    agent_id: str | None = None                       # 目标 Agent ID


class A2AStandardGateway:
    """A2A 1.0 标准网关 — JSON-RPC 2.0 + Task Card + Agent Card Discovery."""

    async def discover_agents(self, endpoint_url: str) -> A2AAgentCard:
        """GET /.well-known/agent.json → 解析 Agent Card."""
        ...

    async def submit_task(self, agent_card: A2AAgentCard, task: A2ATaskCard) -> A2ATaskCard:
        """JSON-RPC 2.0 request → agent/submitTask."""
        ...

    async def stream_task(self, agent_card: A2AAgentCard, task_id: str) -> AsyncIterator[A2AEvent]:
        """SSE streaming → JSON-RPC 2.0 notifications."""
        ...

    async def get_task(self, agent_card: A2AAgentCard, task_id: str) -> A2ATaskCard:
        """JSON-RPC 2.0 request → agent/getTask."""
        ...
```

### 3.3 FederationPlanDispatcher — Plan 级跨节点分发

```python
# domain/dynamic/services/federation_plan_dispatcher.py — ★ 新增 (约 400 行)

class FederationPlanDispatcher:
    """Phase 26: 跨 Engine Plan 分发器.

    与 FederationRouter (Phase 10) 的区别:
    - FederationRouter: 单节点 RPC 调用 (execution_mode=FEDERATED 的单节点执行)
    - FederationPlanDispatcher: Plan/Wave 级分发 — 把整个 Wave 或 Plan 片段分发给远端 Engine

    分发策略:
    1. Capability-based: 按每个 Wave 节点的 agent_slug capability 匹配远端 Engine
    2. Load-balanced: 按远端 Engine 当前负载加权选择
    3. Cost-aware: 按远端 Engine pricing_tier 选择最低成本

    协议: A2A 1.0 Task Card — 每个分发给远端的 Wave 片段打包为一个 Task Card
    """

    async def dispatch_wave(
        self,
        dag_plan: DagPlan,
        wave_index: int,
        blackboard: TieredBlackboard,
        *,
        session: ExecutionSession | None = None,
        manifest_map: dict[str, Any] | None = None,
        ctx: dict[str, Any] | None = None,
    ) -> FederationWaveDispatchResult:
        """Phase 26: 将指定 Wave 的节点分发到远端 Engine 执行.

        流程:
        1. 获取 wave 节点列表
        2. 为每个节点匹配候选远端 Engine (Capability + Load + Cost)
        3. 按 Engine 分组节点 (同一 Engine 的多个节点打包为一个 Task Card)
        4. 通过 A2A 1.0 submit_task 发送到各远端 Engine
        5. 等待结果 (streaming 或 poll)
        6. 结果同步回本地 TieredBlackboard
        7. 返回 FederationWaveDispatchResult (含每个远端执行结果)
        """
        ...

    async def dispatch_sub_plan(
        self,
        sub_plan: DagPlan,
        *,
        target_engine_id: str | None = None,
        blackboard: TieredBlackboard | None = None,
        ctx: dict[str, Any] | None = None,
    ) -> FederationSubPlanDispatchResult:
        """Phase 26: 将子计划 (PlanTree 嵌套 Plan) 整体分发给远端 Engine 执行.

        场景: PlanTree 中某个子 Plan 的 Agent 全部在远端 Engine B 上 → 整个子 Plan 打包分发
        """
        ...
```

### 3.4 PlanCompiler 集成 FederationDispatcher

```python
# plan_compiler.py — compile_to_pregel() 追加 Federation 分析

async def compile_to_pregel(self, dag_plan, *, ...):
    ...
    # Phase 26: 分析 Plan 是否可以 federation 优化
    federation_analysis = None
    if get_settings().enable_federation_plan_dispatch:
        federation_analysis = await self._federation_analyzer.analyze(
            dag_plan, manifest_map=manifest_map
        )

    return PregelCompiledPlan(
        ...
        federation_plan=federation_analysis,  # 建议的 Wave 分发策略
    )
```

### 3.5 Settings 新开关

```python
# ── Phase 26: A2A Standard + FederationPlanDispatcher ──────────────
enable_a2a_standard: bool = Field(
    default=False,
    description="Phase 26: 启用 Linux Foundation A2A 1.0 标准协议（默认 False, 保持自定义 a2a.py 兼容）",
)
enable_federation_plan_dispatch: bool = Field(
    default=False,
    description="Phase 26: 启用 FederationPlanDispatcher 跨 Engine Wave 级 Plan 分发（默认 False, fallback 到 FederationRouter 节点级 RPC）",
)
federation_dispatch_strategy: Literal["capability", "load_balanced", "cost_aware", "auto"] = Field(
    default="auto",
    description="Phase 26: FederationPlanDispatcher 分发策略",
)
federation_dispatch_min_nodes_per_wave: int = Field(
    default=2, ge=1, le=20,
    description="Phase 26: 触发 Federation 分发的 Wave 最小节点数（低于此值走本地执行）",
)
federation_a2a_task_timeout_s: int = Field(
    default=300, ge=30, le=3600,
    description="Phase 26: A2A Task Card 单次分发超时（秒）",
)
```

### 3.6 新增/修改文件清单

| 文件 | 类型 | 行数增量 |
|------|------|---------|
| `protocol/a2a_standard.py` | **新增** | ≈500 |
| `protocol/a2a_agent_card.py` | **新增** | ≈150 |
| `domain/dynamic/services/federation_plan_dispatcher.py` | **新增** | ≈400 |
| `domain/dynamic/services/planner_agent.py` | 追加 FederationDispatcher 集成 | ≈60 |
| `infrastructure/federation/gateway.py` | 追加 A2A 1.0 Agent Card discovery | ≈80 |
| `config/settings.py` | 追加 Phase 26 开关 | ≈25 |

---

## 四、Phase 27 — PlanMemory → Reflection Database 深化

### 4.1 问题诊断

Phase 5 `plan_memory.py` 已实现：
- Plan query → DagPlan 向量检索（pgvector + in-memory 双后端）
- 质量感知排序（success + feedback + latency 加权）
- Plan Adaptation（相似 Plan 找到后 LLM 适配）

**核心缺陷**：Reflection 信号链断裂——SupervisorLoop 每轮迭代产生的 SelfReflection 信号、BatchReplanner 的 S1-S5 策略选择结果、PlanCompiler 的优化报告、PregelExecutor 的 Wave 执行指标——这些宝贵的"执行经验"**没有回流**到规划层。NativeLLMPlanner 做规划时只能看到 `plan_memory.find_similar()` 返回的历史 Plan，看不到"这个 Plan 为什么成功/失败、哪个 Replanner 策略在这种场景好用、哪个 Agent 选错了"。

### 4.2 架构设计

```python
# domain/dynamic/services/reflection_database.py — ★ 新增 (约 450 行)

class ReflectionDatabase:
    """Phase 27: 执行经验反思数据库 — PlanMemory 的深化版.

    三层存储架构:
    ┌─────────────────────────────────────────────────┐
    │ Layer 3: RunExperienceStore                     │
    │ 按 Run 粒度存储: 完整 DagPlan + Wave 执行指标 +  │
    │ Replanner 决策历史 + SelfReflection 信号 +       │
    │ PlanCompiler 优化报告                           │
    │ 后端: PostgreSQL (run_experiences 表)            │
    ├─────────────────────────────────────────────────┤
    │ Layer 2: WaveExecutionStore                     │
    │ 按 Wave 粒度存储: WaveStepResult + Blackboard   │
    │ 关键键值对 + Wave 级 Reflection 信号              │
    │ 后端: PostgreSQL (wave_executions 表)            │
    ├─────────────────────────────────────────────────┤
    │ Layer 1: PlanMemory (Phase 5 已有)               │
    │ Query → DagPlan 向量检索 + 质量感知排序           │
    │ 后端: pgvector + in-memory                       │
    └─────────────────────────────────────────────────┘

    消费方式: NativeLLMPlanner 在 plan() 调用时, 除了 find_similar(),
    还调用 reflection_database.get_execution_experience() 获取
    相似历史 Run 的详细执行经验 (Replanner 策略命中率、Agent 匹配错误、
    瓶颈节点、反思信号摘要), 注入 Plan Prompt.
    """

    async def store_run_experience(
        self,
        run_id: str,
        dag_plan: DagPlan,
        *,
        wave_results: list[Any],
        replanner_history: list[Any],
        reflections: list[WaveReflection],
        compiler_report: PlanValidationReport | None = None,
        final_success: bool = True,
        total_latency_ms: float = 0.0,
        total_tokens: int = 0,
    ) -> str:
        """Phase 27: 完整 Run 经验存储 — Run 结束时调用一次, 存储到 Layer 3."""
        ...

    async def get_execution_experience(
        self,
        user_query: str,
        *,
        top_k: int = 3,
        min_similarity: float = 0.4,
        complexity_level: str | None = None,
    ) -> list[RunExperience]:
        """Phase 27: 获取相似历史 Run 的详细执行经验.

        与 PlanMemory.find_similar() 的区别:
        - find_similar() 返回 DagPlan + 质量评分 (用于 Plan Adaptation)
        - get_execution_experience() 返回完整 Run Experience (用于 Plan Prompt 增强)

        RunExperience 包含:
        - 历史 DagPlan 拓扑
        - 成功/失败 Wave 分布
        - Replanner 策略选择 + 命中率
        - SelfReflection 反思信号摘要 (assumption_broken / agent_mismatch / bottleneck)
        - PlanCompiler 校验/优化报告
        """
        ...

    def format_for_planner_prompt(self, experiences: list[RunExperience]) -> str:
        """Phase 27: 将 RunExperience 格式化为 NativeLLMPlanner 可直接注入的 prompt 片段."""
        ...
```

### 4.3 NativeLLMPlanner 集成 ReflectionDatabase

```python
# llm_native_planner.py — plan() 追加 experience_context 参数

async def plan(
    self,
    user_query: str,
    *,
    available_agents: list[dict[str, Any]] | None = None,
    complexity_level: str | None = None,
    reflection_context: WaveReflection | None = None,       # Phase 18 已有
    experience_context: str | None = None,                  # ★ Phase 27 新增
) -> PlannerOutput | None:
    ...

    # Phase 27: 如果有执行经验, 注入到 prompt
    experience_hint = ""
    if experience_context and get_settings().enable_reflection_database:
        experience_hint = EXPERIENCE_HINT.format(experiences=experience_context)

    prompt = NATIVE_PLANNER_USER_PROMPT.format(
        ...
        experience_hint=experience_hint,  # Phase 27 注入
    )
```

### 4.4 PlanCompiler 集成 ReflectionDatabase

```python
# plan_compiler.py — compile_to_pregel() 追加经验校验

async def compile_to_pregel(self, dag_plan, *, ...):
    ...
    # Phase 27: 用历史经验做"反模式"检测
    anti_pattern_warnings = []
    if get_settings().enable_reflection_database:
        anti_pattern_warnings = await self._anti_pattern_detector.check(
            dag_plan, reflection_db=self._reflection_db
        )

    return PregelCompiledPlan(
        ...
        anti_pattern_warnings=anti_pattern_warnings,  # 历史经验中多次失败的 Plan 模式
    )
```

### 4.5 Settings 新开关

```python
# ── Phase 27: Reflection Database ───────────────────────────────
enable_reflection_database: bool = Field(
    default=False,
    description="Phase 27: 启用执行经验反思数据库（默认 False, PlanMemory 保持独立运行）",
)
reflection_db_top_k_experiences: int = Field(
    default=3, ge=1, le=10,
    description="Phase 27: 每次规划时注入的历史 Run 经验数量",
)
reflection_db_store_on_run_end: bool = Field(
    default=True,
    description="Phase 27: Run 结束时是否自动存储执行经验",
)
reflection_db_prompt_injection_enabled: bool = Field(
    default=False,
    description="Phase 27: 是否将执行经验注入 NativeLLMPlanner prompt（默认 False, 先观察离线效果再开启）",
)
```

---

## 五、Phase 28 — OTel 全链路追踪

### 5.1 问题诊断

Phase 24 已实现 `otel_middleware.py`，但覆盖率不足：

| 组件 | 当前 OTel 覆盖 | 缺失 |
|------|---------------|------|
| Agent 执行 | ✅ otel_middleware 做 Agent 级 Span | — |
| SupervisorLoop 迭代 | ❌ 无独立 Span | 每轮 iteration 没有 Span，无法看到 REPLAN/ADAPT/FINISH 的决策时间点 |
| Wave 执行 | ❌ 无独立 Span | PregelExecutor 每个 Wave 没有独立 Span |
| Node 执行 | ⚠️ 部分覆盖 | LangGraph Pregel 原生有 Span，但与业务层 Span 没有关联 |
| Replanner 决策 | ❌ 无 Span | BatchReplanner 的 S1-S5 策略选择没有 Span |
| PlanCompiler | ❌ 无 Span | 四校验 + 三优化 + Pregel 编译没有 Span |
| SelfReflection | ❌ 无 Span | QualitativeReflector 没有 Span |
| event_bus 事件 | ❌ 无 trace context 传递 | publish/subscribe 不携带 trace_id，消费方 Span 无法关联 |
| DeltaCheckpoint | ❌ 无 Span | checkpoint save/replay 没有 Span |

### 5.2 架构设计

```python
# infrastructure/observability/otel_trace.py — ★ 全链路追踪门面 (约 350 行)

class RunTracer:
    """Phase 28: 单次 Run 全链路追踪管理器.

    设计原则: 一个 Run 对应一个 OTel Trace, 每个关键阶段一个 Span,
    trace context 通过 ContextVar 透传到所有异步调用 (asyncio.create_task, event_bus).

    Span 层级 (从根到叶子):
    Run (root span)
    ├── SupervisorIteration 1
    │   ├── PlanCompiler.compile (如果是 ADAPT 分支)
    │   ├── PregelExecutor.wave[0]
    │   │   ├── Node: n1 (Agent 执行)
    │   │   └── Node: n2 (Agent 执行)
    │   ├── SelfReflection.reflect
    │   └── Supervisor.decision (LLM 调用)
    ├── SupervisorIteration 2
    │   ├── BatchReplanner.batch_replan
    │   │   ├── Replanner S2 (capability switch)
    │   │   └── Replanner S5 (expand)
    │   ├── PregelExecutor.wave[1]
    │   │   └── Node: n3 ...
    │   └── Supervisor.decision
    ├── DeltaCheckpoint.save (每轮)
    └── Run.finalize
    """

    def __init__(self, run_id: str, query: str, complexity_level: str):
        self._root_span = trace.get_current_span()
        ...

    def start_span(
        self,
        name: str,
        *,
        parent_span: Span | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> tuple[Span, Context]:
        """创建子 Span + Context, 返回后用 `with context:` 包裹异步代码块."""
        ...

    def end_span(self, span: Span, *, status_code: str = "OK", attributes: dict[str, Any] | None = None):
        span.set_status(Status(status_code))
        if attributes:
            for k, v in attributes.items():
                span.set_attribute(k, v)
        span.end()

    def link_event_bus(self, trace_id: str, span_id: str) -> dict[str, str]:
        """生成 trace_context dict 供 event_bus 携带, 消费方用 .with_trace_context() 恢复 Span."""
        return {"trace_id": trace_id, "span_id": span_id, "traceparent": f"00-{trace_id}-{span_id}-01"}


# infrastructure/event_bus/pg_event_bus.py — Phase 28 改造

async def publish(self, event_type: str, payload: Any, *, trace_context: dict[str, str] | None = None):
    """追加 trace_context 参数 — publish 时携带, subscribe 时恢复."""
    ...
    # Phase 28: 如果有 trace_context, 注入到 payload metadata
    if trace_context:
        metadata = payload.setdefault("_otel_trace_context", trace_context)
    ...

async def subscribe(self, event_type: str, handler: Callable, *, with_trace_context: bool = False):
    """Phase 28: 消费端可以请求 trace context 恢复."""
    async def wrapped_handler(event):
        if with_trace_context and "_otel_trace_context" in event.payload:
            with self._tracer.restore_context(event.payload["_otel_trace_context"]):
                await handler(event)
        else:
            await handler(event)
    ...
```

### 5.3 PlannerAgent 集成 OTel 全链路

```python
# planner_agent.py — 每个节点加 OTel Span

async def _state_node(self, state) -> dict[str, Any]:
    # Phase 28: SupervisorIteration Span
    tracer = state["_tracer"]
    span, ctx = tracer.start_span(f"supervisor_iteration_{state.get('iteration', 1)}")
    try:
        with ctx:
            ...  # 原有逻辑
    finally:
        tracer.end_span(span, status_code="OK")
```

### 5.4 Settings 新开关

```python
# ── Phase 28: OTel Full Chain Trace ────────────────────────────────
enable_otel_full_chain: bool = Field(
    default=False,
    description="Phase 28: 启用全链路 OTel 追踪（默认 False, 保持 Phase 24 基础 otel_middleware 兼容）",
)
otel_trace_event_bus_enabled: bool = Field(
    default=False,
    description="Phase 28: event_bus 事件是否携带 trace context（默认 False, 增加事件体积）",
)
otel_trace_delta_checkpoint_enabled: bool = Field(
    default=True,
    description="Phase 28: DeltaCheckpoint save/replay 是否记录 OTel Span",
)
otel_trace_backend: Literal["jaeger", "zipkin", "otlp", "console"] = Field(
    default="otlp",
    description="Phase 28: OTel Trace 后端",
)
otel_otlp_endpoint: str = Field(
    default="http://localhost:4317",
    description="Phase 28: OTLP gRPC endpoint",
)
```

---

## 六、Phase 29 — Cognitive Reflection + Plan Mutation

### 6.1 问题诊断

Phase 18 `self_reflection.py` 已实现：
- QuantitativeEvaluator（Phase 9 MetaCognition 规则层复用）
- QualitativeReflector（LLM 语义反思层）
- WaveReflection 产出 assumption_broken / agent_mismatch / bottleneck / plan_structure_flawed 信号
- 反思信号写 TieredBlackboard.shared 层
- 反思信号影响 Supervisor 决策（覆盖 REPLAN → ADAPT）

**核心缺陷**：Self-Reflection **只能改决策，不能改 Plan**。当 QualitativeReflector 发现"Plan 结构有问题（plan_structure_flawed=True, confidence=0.9）"时，它能触发 Supervisor 走 ADAPT 分支重新规划——但它不能直接产出 DagPlanPatch 修改现有 Plan（比如"把节点 A 的 agent_slug 从 researcher 换成 analyst"或者"在节点 B 和 C 之间插入一个 verify 节点"）。

### 6.2 架构设计

```python
# domain/dynamic/services/self_reflection.py — ★ Phase 29 深化 CognitiveReflection

@dataclass
class CognitiveReflectionResult:
    """Phase 29: 认知反思结果 — 比 WaveReflection 多 Plan Mutation 能力."""
    # Phase 18 已有字段 (WaveReflection 继承)
    wave_index: int
    assumption_broken: bool
    agent_mismatch_detected: bool
    mismatched_node_ids: list[str]
    bottleneck_node_ids: list[str]
    plan_structure_flawed: bool
    suggested_adaptation: str
    confidence: float

    # ★ Phase 29 新增: 直接产出的 Plan 修改建议
    suggested_plan_patch: DagPlanPatch | None = None    # 直接修改 Plan 拓扑/节点
    suggested_mode_changes: dict[str, str] = Field(default_factory=dict)  # node_id → new execution_mode
    suggested_capability_switches: dict[str, str] = Field(default_factory=dict)  # node_id → new agent_slug
    suggested_new_nodes: list[DagNode] = Field(default_factory=list)  # 建议新增的节点
    suggested_node_removals: list[str] = Field(default_factory=list)  # 建议移除的节点
    suggested_wave_restructure: bool = False            # 是否建议 PlanCompiler 重新做 Wave 平衡

    # ★ Phase 29 新增: Reflection Context (供下一次迭代消费)
    reflection_context: ReflectionContext | None = None


class CognitiveReflector:
    """Phase 29: 认知反思器 — 双层决策 + Plan Mutation.

    与 Phase 18 SelfReflectionService 的关系:
    - SelfReflectionService 保留 QuantitativeEvaluator 快速路径
    - CognitiveReflector 作为 QualitativeReflector 的增强版,
      产出包含 PlanPatch 的 CognitiveReflectionResult
    """

    async def reflect_with_mutation(
        self,
        plan: DagPlan,
        wave_index: int,
        wave_progress: WaveProgress,
        blackboard: TieredBlackboard,
        *,
        session: ExecutionSession | None = None,
        ctx: dict[str, Any] | None = None,
    ) -> CognitiveReflectionResult:
        """Phase 29: 认知反思 + Plan 修改建议.

        流程:
        1. 调用 Phase 18 的 reflect_after_wave() 获得 WaveReflection
        2. 如果 WaveReflection.confidence < threshold → 返回无 PlanPatch
        3. 如果 WaveReflection.plan_structure_flawed or agent_mismatch_detected or bottleneck 非空:
           调用 LLM 生成 DagPlanPatch (基于 WaveReflection 信号)
        4. 验证 Patch 合法性 (PlanCompiler.PlanValidationReport)
        5. 组装 CognitiveReflectionResult 并返回
        """
        ...
```

### 6.3 SupervisorLoop 集成 CognitiveReflection

```python
# planner_agent.py — _supervise_node Phase 29 改造

async def _supervise_node(self, state) -> dict[str, Any]:
    # Phase 28 OTel Span
    tracer = state["_tracer"]
    supervise_span, ctx = tracer.start_span("supervise_node")
    try:
        with ctx:
            # ... Phase 11 原有 Supervisor 决策逻辑 ...

            # Phase 29: CognitiveReflection (替换 Phase 18 SelfReflection)
            if get_settings().enable_cognitive_reflection:
                cognitive_result = await self._cognitive_reflector.reflect_with_mutation(
                    plan=state["dag_plan"],
                    wave_index=state["current_wave_index"],
                    wave_progress=self._build_wave_progress(state),
                    blackboard=state.get("blackboard"),
                    session=state.get("session"),
                )

                # ★ Phase 29 核心: 如果 Reflection 产出了 DagPlanPatch, 直接应用
                if cognitive_result.suggested_plan_patch and cognitive_result.confidence >= 0.7:
                    try:
                        # Phase 30: 通过统一 Patch 应用器 (见 P30)
                        patch_applied = await self._patch_applicator.apply(
                            state["dag_plan"],
                            cognitive_result.suggested_plan_patch,
                            session=state.get("session"),
                            source="cognitive_reflection",
                        )
                        if patch_applied:
                            tracer.end_span(supervise_span, attributes={"patch_applied": True})
                    except PatchConflictError:
                        # Patch 冲突 → 降级为 REPLAN 决策
                        state["supervisor_decision"] = "REPLAN"

                # Phase 18 保留: 反思信号影响 Supervisor 决策覆盖
                ...
    finally:
        tracer.end_span(supervise_span)
```

### 6.4 Reflection Prompt 升级

```python
# llm_native_planner_prompts.py — REFLECTION_PROMPT v2 (含 PlanPatch 生成)

REFLECTION_PROMPT_V2 = """You are a Plan Reflector with Plan Mutation capability.
Your job: after each wave completes, diagnose the plan and optionally produce a DagPlanPatch to fix issues.

## Wave Summary
{wave_summary}

## Planner Original Assumptions
{plan_assumptions}

## Blackboard Snapshot
{blackboard_summary}

## Failed Node Details
{failed_node_details}

## DagPlan Current Topology (JSON)
{dag_plan_json}

## Decision Dimensions
1. assumption_broken / agent_mismatch_detected / bottleneck_node_ids / plan_structure_flawed
2. PlanPatch suggestions (if confidence >= 0.7):
   - modify_nodes: {{node_id: {{agent_slug: "...", execution_mode: "..."}}}}
   - add_nodes: [{{node_id, agent_slug, task_description, depends_on}}]
   - remove_nodes: [node_ids]
   - add_edges: [[from, to]]
   - remove_edges: [[from, to]]

Rules for PlanPatch:
- Do NOT create cycles
- Do NOT remove nodes that have already completed
- Do NOT change depends_on of nodes that have started executing

Respond with JSON:
{{
  "assumption_broken": true/false,
  "agent_mismatch_detected": true/false,
  "mismatched_node_ids": ["n1"],
  "bottleneck_node_ids": ["n3"],
  "plan_structure_flawed": true/false,
  "confidence": 0.0-1.0,
  "plan_patch": {{
    "modify_nodes": {{}},
    "add_nodes": [],
    "remove_nodes": [],
    "add_edges": [],
    "remove_edges": []
  }}
}}
"""
```

### 6.5 Settings 新开关

```python
# ── Phase 29: Cognitive Reflection + Plan Mutation ──────────────────
enable_cognitive_reflection: bool = Field(
    default=False,
    description="Phase 29: 启用认知反思层 (产出 DagPlanPatch, 替换 Phase 18 SelfReflection)",
)
cognitive_reflection_patch_confidence_threshold: float = Field(
    default=0.7, ge=0.5, le=0.95,
    description="Phase 29: 反思产出 DagPlanPatch 的最低置信度阈值",
)
cognitive_reflection_max_patch_nodes: int = Field(
    default=5, ge=1, le=15,
    description="Phase 29: 单次反思 Patch 最多修改/新增/移除的节点数上限",
)
cognitive_reflection_auto_apply_patch: bool = Field(
    default=False,
    description="Phase 29: 是否自动应用反思产出的 DagPlanPatch (默认 False, 先只产出信号观察)",
)
```

---

## 七、Phase 30 — Replanner 全链路 DagPlanPatch 原子操作统一

### 7.1 问题诊断

当前 Plan 修改路径 **分散在 6 个模块中**，没有统一原子操作：

| 模块 | Plan 修改方式 | 问题 |
|------|-------------|------|
| BatchReplanner (P12) | ✅ DagPlanPatch | 唯一正确实现 |
| Replanner S1-S4/S5 (P3/P5/P8) | ❌ 直接 mutate DagPlan | 并发安全隐患、无法回滚 |
| DynamicNodeManager (P8) | ❌ 直接 mutate DagPlan | 与 Replanner 并行调用时冲突 |
| PlanCompiler 优化 (P19) | ⚠️ 修改后返回新 DagPlan | CompiledStateGraph 需要重新 compile |
| Supervisor ADAPT 分支 (P11) | ❌ 整体替换 dag_plan 字段 | 旧 Plan 丢失 DeltaCheckpoint 关联 |
| CognitiveReflection (P29) | ✅ DagPlanPatch | Phase 29 新增，正确实现 |

**核心矛盾**：当 BatchReplanner 和 DynamicNodeManager 并发修改同一 DagPlan 时，DagPlan 内部的 `nodes` 字典和 `depends_on` 列表会出现不一致。DagPlanPatch 的原子语义（modify_nodes/add_nodes/remove_nodes/add_edges/remove_edges）可以安全合并，但当前各模块没有走这个统一入口。

### 7.2 架构设计

```python
# domain/dynamic/services/patch_applicator.py — ★ 统一 Patch 应用器 (约 250 行)

class PatchConflictError(Exception):
    """两个 DagPlanPatch 冲突 (如同时修改同一节点的 agent_slug)."""
    conflicting_fields: list[str]


class DagPlanPatchApplicator:
    """Phase 30: 统一 DagPlanPatch 原子操作应用器.

    设计原则:
    1. 所有 Plan 修改必须先构建 DagPlanPatch, 再通过本类 apply() 原子应用
    2. 应用前做冲突检测: compare_patches(patch_a, patch_b) → ConflictResult
    3. 应用后自动触发 PlanCompiler 重新编译 (如果 enable_pregel_execution=True)
    4. 应用后自动更新 TieredBlackboard 的 plan_version
    5. 应用后自动记录 DeltaCheckpoint

    调用方统一入口:
    - Replanner S1-S5 → 构建 DagPlanPatch → applicator.apply()
    - BatchReplanner (P12) → 直接 applicator.apply() (已有 DagPlanPatch)
    - DynamicNodeManager (P8) → 构建 DagPlanPatch → applicator.apply()
    - CognitiveReflection (P29) → 直接 applicator.apply() (已有 DagPlanPatch)
    - Supervisor ADAPT (P11) → 新 Plan → 转换为 DagPlanPatch → applicator.apply()
    """

    async def apply(
        self,
        dag_plan: DagPlan,
        patch: DagPlanPatch,
        *,
        source: str = "unknown",
        session: ExecutionSession | None = None,
        conflict_strategy: Literal["abort", "merge_last_wins", "ask_supervisor"] = "abort",
        ctx: dict[str, Any] | None = None,
    ) -> bool:
        """Phase 30: 原子应用 DagPlanPatch 到 DagPlan.

        流程:
        1. 冲突检测 (对比 dag_plan 当前版本 vs patch base_version)
        2. 冲突策略处理: abort → raise PatchConflictError; merge → 合并后重检; ask → 返回待 Supervisor 决策
        3. 应用 patch (setattr + list append/remove, 全部在 DagPlan._lock 内完成)
        4. 自动 reassign node_ids (remove_nodes 后 reindex add_nodes)
        5. 重新计算 waves (DagPlan.recompute_waves() 自动调用)
        6. TieredBlackboard 更新 plan_version
        7. DeltaCheckpoint 记录 patch 版本
        8. OTel Span 记录 patch 应用结果
        """
        ...

    def compare_patches(
        self,
        existing_patch: DagPlanPatch,
        incoming_patch: DagPlanPatch,
    ) -> ConflictResult:
        """Phase 30: 两个 Patch 冲突检测.

        冲突类型:
        - modify_nodes 同一 node_id 被两个 patch 修改
        - add_nodes 同一 node_id 被两个 patch 创建
        - remove_nodes 某 patch 移除的节点, 被另一个 patch modify
        - add_edges 与 remove_edges 有重叠
        """
        ...


# domain/entities/dag_plan_patch.py — DagPlanPatch V2 扩展

class DagPlanPatch(BaseModel):
    """Phase 30: DagPlanPatch V2 — 支持 source + reasoning + base_version."""
    # Phase 12 已有字段
    plan_id: str
    base_version: int = 0
    modify_nodes: dict[str, DagNodePatch] = Field(default_factory=dict)
    add_nodes: list[DagNode] = Field(default_factory=list)
    remove_nodes: list[str] = Field(default_factory=list)
    add_edges: list[tuple[str, str]] = Field(default_factory=list)
    remove_edges: list[tuple[str, str]] = Field(default_factory=list)

    # ★ Phase 30 新增
    source: Literal[
        "replanner_s1", "replanner_s2", "replanner_s3", "replanner_s4", "replanner_s5",
        "batch_replanner", "dynamic_node_manager", "cognitive_reflection",
        "supervisor_adapt", "plan_compiler_optimize", "manual_intervention"
    ] = "unknown"
    reasoning: str = ""                              # Patch 产出的原因说明
    created_at: float = Field(default_factory=time.time)
    estimated_impact: dict[str, Any] = Field(default_factory=dict)  # 预估影响 (waves_count, cost_delta, latency_delta)
```

### 7.3 Replanner S1-S4/S5 改造

```python
# replanner.py — Phase 30: 所有 S1-S4/S5 返回 DagPlanPatch

async def replan_s2_switch_agent(self, plan, failed_node, manifest_map, ...) -> DagPlanPatch:
    # Phase 30: 原来直接 plan.nodes[node_id].agent_slug = new_agent
    # 现在:
    patch = DagPlanPatch(
        plan_id=plan.plan_id,
        base_version=plan.version,
        modify_nodes={failed_node: DagNodePatch(agent_slug=new_agent)},
        source="replanner_s2",
        reasoning=f"Agent {failed_node} 失败, 切换到能力相近的 {new_agent}",
    )
    return patch
    # 调用方 (Supervisor/BatchReplanner) 收到 patch 后统一走 applicator.apply()
```

### 7.4 Settings 新开关

```python
# ── Phase 30: DagPlanPatch 全链路统一 ──────────────────────────
enable_patch_unification: bool = Field(
    default=False,
    description="Phase 30: 启用 DagPlanPatch 全链路统一 (强制所有 Plan 修改走 PatchApplicator, 禁止直接 mutate)",
)
patch_conflict_strategy: Literal["abort", "merge_last_wins", "ask_supervisor"] = Field(
    default="abort",
    description="Phase 30: DagPlanPatch 冲突处理策略",
)
patch_auto_recompile_pregel: bool = Field(
    default=True,
    description="Phase 30: Patch 应用后是否自动触发 PlanCompiler.compile_to_pregel() 重新编译",
)
```

### 7.5 新增/修改文件清单

| 文件 | 类型 | 行数增量 |
|------|------|---------|
| `domain/dynamic/services/patch_applicator.py` | **新增** | ≈250 |
| `domain/entities/dag_plan_patch.py` | 追加 source/reasoning/estimated_impact | ≈40 |
| `domain/dynamic/services/replanner.py` | S1-S4/S5 改为返回 DagPlanPatch | ≈120 |
| `domain/dynamic/services/dynamic_node_manager.py` | 改为构建 DagPlanPatch | ≈80 |
| `domain/dynamic/services/batch_replanner.py` | 统一走 applicator.apply() | ≈40 |
| `domain/dynamic/services/planner_agent.py` | Supervisor ADAPT 分支走 Patch | ≈50 |
| `config/settings.py` | 追加 Phase 30 开关 | ≈15 |

---

## 八、Phase 31 — 前端 V3 可视化控制台

### 8.1 问题诊断

当前前端（Vue 3 + Element Plus）已存在基础组件，但缺乏以下核心可视化能力：

| 能力域 | 当前状态 | 缺失 |
|--------|---------|------|
| DagPlan 拓扑 | 文本展示 waves | 交互式画布、节点拖拽、边编辑、实时状态上色 |
| CausalGraph | 无展示 | 因果边（cond_on/causes/fallback）可视化、循环检测标记 |
| PlanTree | 无展示 | 多层嵌套子计划树形视图、递归展开/折叠 |
| SupervisorLoop | 静态展示 decision 结果 | 迭代时间线、LLM 调用 span、Reflection 信号时间点 |
| Plan Diff | 无展示 | Replanner 前后 Plan Topology 对比（新增/删除/修改节点高亮）|
| TieredBlackboard | 无展示 | Live Inspector、可按 wave 过滤、shared vs private 区分 |
| OTel Trace | 无展示 | Run→Wave→Node→Replanner→Reflection Span 树、嵌入 Jaeger |
| Streaming 进度 | Wave 级别 | Token 级流式输出、LangGraph stream events 实时面板 |

### 8.2 V3 控制台架构

```
frontend/
├── src/
│   ├── api/
│   │   ├── generated/              # ★ Phase 31: orval 自动生成
│   │   │   ├── types.ts           # 从后端 OpenAPI 自动生成 TS 类型
│   │   │   ├── supervisor.ts      # SupervisorLoop API
│   │   │   ├── plan.ts            # DagPlan/PlanTree API
│   │   │   ├── blackboard.ts      # TieredBlackboard API
│   │   │   ├── replanner.ts       # Replanner/BatchReplanner API
│   │   │   ├── reflection.ts      # SelfReflection/CognitiveReflection API
│   │   │   ├── otel.ts            # OTel Trace API
│   │   │   └── a2a.ts             # A2A Task Card API
│   │   └── sse/
│   │       └── event_bus.ts       # Phase 24 已有 SSE, Phase 28 追加 trace context
│   ├── stores/                     # ★ Phase 31: Pinia 扩展
│   │   ├── run.ts                  # Run 基础状态
│   │   ├── plan.ts                 # DagPlan 拓扑 + Wave 状态
│   │   ├── plan_tree.ts            # PlanTree 树形状态 (★ 新增)
│   │   ├── causal_graph.ts         # CausalGraph 状态 (★ 新增)
│   │   ├── supervisor.ts           # SupervisorLoop 迭代时间线 (★ 新增)
│   │   ├── blackboard.ts           # TieredBlackboard Live 状态 (★ 新增)
│   │   ├── replanner.ts            # Replanner 决策历史 (★ 新增)
│   │   ├── reflection.ts           # Reflection 信号 (★ 新增)
│   │   ├── diff.ts                 # Plan Diff 状态 (★ 新增)
│   │   └── otel_trace.ts           # OTel Span 树 (★ 新增)
│   ├── views/
│   │   └── run-detail/             # ★ Phase 31: 运行详情页 (核心页面)
│   │       ├── RunDetailPage.vue   # 主容器, 三栏布局: 左 Plan 画布 + 中间 Timeline + 右 Inspector
│   │       ├── panels/             # 右侧 Inspector 可切换面板
│   │       │   ├── BlackboardInspector.vue    # TieredBlackboard Live Inspector
│   │       │   ├── ReflectionPanel.vue        # Reflection 信号时间线
│   │       │   ├── ReplannerHistoryPanel.vue  # Replanner 决策历史 + Patch
│   │       │   ├── OTelTracePanel.vue         # OTel Span 树
│   │       │   └── A2ATaskPanel.vue           # Federation A2A Task Card 状态
│   │       └── modals/
│   │           ├── PlanDiffModal.vue          # Replanner 前后 Plan 对比
│   │           └── PregelStreamModal.vue      # LangGraph stream events 详情
│   ├── components/                 # ★ Phase 31: 核心可视化组件
│   │   ├── dag-canvas/
│   │   │   ├── DagCanvas.vue              # DagPlan 交互式拓扑画布 (G6 驱动)
│   │   │   ├── CausalEdgeOverlay.vue      # CausalGraph 因果边覆盖层
│   │   │   └── WaveGroup.vue              # Wave 分组 + 并行度标记
│   │   ├── plan-tree/
│   │   │   ├── PlanTreeCanvas.vue         # PlanTree 树形视图 (G6 Tree 布局)
│   │   │   └── SubPlanNode.vue            # 子计划节点, 点击展开子画布
│   │   ├── timeline/
│   │   │   ├── SupervisorTimeline.vue     # SupervisorLoop 迭代时间线 (D3 驱动)
│   │   │   ├── WaveBar.vue                # 单 Wave 条形图, 节点完成状态上色
│   │   │   └── DecisionMarker.vue         # REPLAN/ADAPT/FINISH 决策标记点
│   │   ├── plan-diff/
│   │   │   └── PlanDiffView.vue           # Before/After Plan 拓扑并排对比
│   │   └── streaming/
│   │       ├── TokenStream.vue            # Token 级流式输出面板
│   │       └── EventBusLog.vue            # event_bus 事件实时日志
```

### 8.3 核心组件设计

#### 8.3.1 DagCanvas.vue — DagPlan 交互式拓扑画布

```vue
<script setup lang="ts">
import G6 from '@antv/g6';
import { usePlanStore } from '@/stores/plan';
import { useBlackboardStore } from '@/stores/blackboard';

const planStore = usePlanStore();
const blackboardStore = useBlackboardStore();

const graphRef = ref<HTMLDivElement>();
let graph: G6.Graph;

watch(() => planStore.currentPlan, (newPlan) => {
  if (!graph || !newPlan) return;
  const nodes = newPlan.nodes.map(n => ({
    id: n.node_id,
    data: {
      label: `${n.node_id}\n${n.agent_slug}`,
      status: planStore.getNodeStatus(n.node_id),  // pending/running/success/failed
      wave_index: newPlan.node_wave_map.get(n.node_id),
      execution_mode: n.execution_mode,
      tokens_used: blackboardStore.getNodeMetric(n.node_id, 'tokens'),
    }
  }));

  const edges = [];
  // depends_on edges
  newPlan.nodes.forEach(n => {
    n.depends_on.forEach(dep => {
      edges.push({ source: dep, target: n.node_id, data: { type: 'depends_on' } });
    });
  });
  // ★ Phase 31: CausalGraph causal edges
  planStore.currentCausalGraph?.causal_edges.forEach(e => {
    edges.push({
      source: e.from, target: e.to,
      data: { type: e.edge_type, cond_expression: e.condition_expression }
    });
  });

  graph.setData({ nodes, edges });
  graph.render();
});
</script>
```

#### 8.3.2 SupervisorTimeline.vue — SupervisorLoop 迭代时间线

```vue
<script setup lang="ts">
import * as d3 from 'd3';
import { useSupervisorStore } from '@/stores/supervisor';

const supervisorStore = useSupervisorStore();

// 时间线布局: X 轴=时间, Y 轴=迭代序号
// 每轮迭代显示: plan→exec→reflect→supervise 四个阶段
// 决策结果用颜色标记: CONTINUE(绿)/REPLAN(橙)/ADAPT(蓝)/FINISH(金)/ABORT(红)

watch(() => supervisorStore.iterations, (iters) => {
  // D3 渲染迭代时间线
  const svg = d3.select(timelineRef.value);
  svg.selectAll('.iteration-row').remove();

  iters.forEach((iter, idx) => {
    const row = svg.append('g').attr('class', 'iteration-row');
    // 渲染 plan/exec/reflect/supervise 四个矩形
    // 渲染 decision marker
  });
});
</script>
```

#### 8.3.3 PlanDiffView.vue — Replanner 前后 Plan 对比

```vue
<script setup lang="ts">
// Phase 31: Plan Diff 对比视图
// 左右并排展示 Before Plan 和 After Plan
// 用颜色区分: 绿色=新增节点, 红色=删除节点, 黄色=修改节点

const props = defineProps<{
  beforePlan: DagPlanViewModel;
  afterPlan: DagPlanViewModel;
  diff: PlanDiffResult;  // { added: [], removed: [], modified: [] }
}>();
</script>
```

### 8.4 API 契约对齐

后端追加以下 API 端点（orval 自动生成前端类型）：

| API | 方法 | 路径 | 归属 Phase |
|-----|------|------|-----------|
| SupervisorLoop 迭代历史 | GET | `/api/v4/run/{run_id}/supervisor/iterations` | 31 |
| PlanTree 树形结构 | GET | `/api/v4/run/{run_id}/plan-tree` | 31 |
| CausalGraph 数据 | GET | `/api/v4/run/{run_id}/causal-graph` | 31 |
| TieredBlackboard Live Snapshot | GET | `/api/v4/run/{run_id}/blackboard/snapshot` | 31 |
| Replanner 决策历史 | GET | `/api/v4/run/{run_id}/replanner/history` | 31 |
| PlanDiff (before/after) | GET | `/api/v4/run/{run_id}/plan/diff` | 31 |
| OTel Span 树 | GET | `/api/v4/run/{run_id}/otel/trace` | 28→31 消费 |
| Reflection Signals | GET | `/api/v4/run/{run_id}/reflections` | 29→31 消费 |
| A2A Task Card 状态 | GET | `/api/v4/run/{run_id}/a2a/tasks` | 26→31 消费 |

### 8.5 新增/修改文件清单

| 文件 | 类型 | 行数增量 |
|------|------|---------|
| `src/views/run-detail/RunDetailPage.vue` | **新增** | ≈300 |
| `src/components/dag-canvas/DagCanvas.vue` | **新增** | ≈250 |
| `src/components/dag-canvas/CausalEdgeOverlay.vue` | **新增** | ≈120 |
| `src/components/plan-tree/PlanTreeCanvas.vue` | **新增** | ≈200 |
| `src/components/timeline/SupervisorTimeline.vue` | **新增** | ≈200 |
| `src/components/plan-diff/PlanDiffView.vue` | **新增** | ≈180 |
| `src/stores/plan_tree.ts` | **新增** | ≈80 |
| `src/stores/causal_graph.ts` | **新增** | ≈60 |
| `src/stores/supervisor.ts` | **新增** | ≈100 |
| `src/stores/blackboard.ts` | **新增** | ≈80 |
| `src/stores/otel_trace.ts` | **新增** | ≈60 |
| `src/api/generated/*.ts` | orval 生成 | ≈500 |
| `orval.config.ts` | **新增** | ≈50 |
| `package.json` | 追加 G6 + D3 + orval 依赖 | — |

---

## 九、Phase 32 — 生产级集成 · Bug 修复 · 性能回归 · 文档统一

### 9.1 问题诊断

Phase 1–31 完成后，存在以下生产级技术债：

| 类别 | 问题 | 影响 |
|------|------|------|
| Settings 管理 | 25+ 开关散落在 `config/settings.py`，无优先级标记、无依赖关系图 | 运维开启组合开关时容易遗漏前置条件 |
| Settings 默认值冲突 | `enable_pregel_execution=False` 但 `pregel_subgraph_merge_enabled=True`（前者关闭后者无意义）| 配置混淆 |
| 端到端测试 | Phase 23 BenchmarkHarness 只有单 Phase 场景测试，无跨 Phase 集成测试 | 升级多个开关后回归风险大 |
| 并发安全 | Phase 30 DagPlan 统一 Patch 前，部分直接 mutate DagPlan 的路径仍在生产链路 | 并发修改时数据不一致 |
| 错误处理 | SupervisorLoop 异常后 DeltaCheckpoint 可能丢失 `current_wave_index` | 恢复时重复执行已完成 Wave |
| Settings 文档 | 散落在各 Phase notes 中，无统一索引 | 新成员上手困难 |

### 9.2 Settings 统一治理

```python
# config/settings_priority.py — ★ 统一 Settings 优先级与依赖关系 (约 80 行)

SETTINGS_PRIORITY_MATRIX: dict[str, SettingMeta] = {
    # Priority P0 — 核心行为开关, 改动需要专项回归
    "enable_pregel_execution": SettingMeta(
        phase=25, priority="P0", default=False,
        dependencies=[],  # 无前置, 但 enable_patch_unification=True 时自动推荐开启
        risk="核心执行引擎切换, 必须通过 Phase 23 BenchmarkHarness 全量测试后开启",
        rollback="关闭后自动 fallback 到 DagExecutorV2",
    ),
    "enable_a2a_standard": SettingMeta(
        phase=26, priority="P0", default=False,
        dependencies=[],
        risk="协议层切换, 现有 Federation 调用方需要适配",
        rollback="关闭后自动切回自定义 a2a.py",
    ),
    "enable_cognitive_reflection": SettingMeta(
        phase=29, priority="P0", default=False,
        dependencies=[],
        risk="反思层升级, 可能产生不合理的 DagPlanPatch",
        rollback="关闭后自动切回 Phase 18 SelfReflection",
    ),
    "enable_patch_unification": SettingMeta(
        phase=30, priority="P0", default=False,
        dependencies=["enable_pregel_execution"],  # 建议先开启 Pregel 再开启 Patch 统一
        risk="强制所有 Plan 修改走 PatchApplicator, 可能暴露隐藏 bug",
        rollback="关闭后 Replanner S1-S5 恢复直接 mutate",
    ),

    # Priority P1 — 增强型开关
    "enable_otel_full_chain": SettingMeta(phase=28, priority="P1", default=False, dependencies=["enable_otel"]),
    "enable_reflection_database": SettingMeta(phase=27, priority="P1", default=False, dependencies=[]),
    "enable_federation_plan_dispatch": SettingMeta(phase=26, priority="P1", default=False, dependencies=["enable_a2a_standard"]),

    # Priority P2 — 运维辅助
    "enable_v3_console": SettingMeta(phase=31, priority="P2", default=False, dependencies=["enable_otel_full_chain"]),
    "pregel_stream_tokens": SettingMeta(phase=25, priority="P2", default=False, dependencies=["enable_pregel_execution"]),
    "cognitive_reflection_auto_apply_patch": SettingMeta(phase=29, priority="P2", default=False, dependencies=["enable_cognitive_reflection", "enable_patch_unification"]),
}


def validate_settings_combo(**overrides) -> list[str]:
    """Phase 32: 校验 Settings 组合合法性, 返回警告列表."""
    warnings = []
    meta = SETTINGS_PRIORITY_MATRIX
    for key, value in overrides.items():
        if key not in meta:
            continue
        m = meta[key]
        if isinstance(value, bool) and value is True:
            for dep in m.dependencies:
                if dep in overrides and overrides[dep] is False:
                    warnings.append(f"{key}={value} 依赖 {dep}, 但 {dep}=False")
    return warnings
```

### 9.3 Bug 修复清单（Phase 32）

| Bug ID | 位置 | 描述 | 修复方案 | 关联 Phase |
|--------|------|------|---------|-----------|
| **BUG-001** | `supervisor.py:run_finalize()` | Supervisor `ABORT` 后 `finalize_node` 未清理 TieredBlackboard.shared 中的 `__session__` 字段 | 在 finalize_node 追加 `blackboard.shared.pop("__session__", None)` | P11/P13 |
| **BUG-002** | `causal.py:detect_cycles()` | 检测到循环时只返回环路径，不标记边类型（是 cond_loop 还是普通 depends_on） | 在 CycleResult 中追加 `edge_types` 字段，区分合法 cond_loop 和非法 depends_on 循环 | P16 |
| **BUG-003** | `delta_store.py:replay()` | DeltaCheckpoint replay 时 `current_wave_index` 从 checkpoint 恢复但 `dag_plan` 可能已经被 Replanner 修改过 | replay 时强制同步 dag_plan.version 到 checkpoint 对应的版本，避免版本漂移 | P12/P17 |
| **BUG-004** | `batch_replanner.py:_merge_patches()` | 两个 DagPlanPatch 同时修改同一节点的 `agent_slug` 时，merge 逻辑只取后者（last_wins），不检查是否都修改了同一字段 | merge 时逐字段比较，冲突字段列入 conflicts 列表返回，让调用方决策 | P12/P30 |
| **BUG-005** | `meta_cognition.py:_rule_layer()` | 规则层的 `consecutive_failures` 计数没有 Wave 边界重置，跨 Wave 累积可能导致误判 | 每 Wave 开始时重置 consecutive_failures 计数器 | P9 |
| **BUG-006** | `tiered_blackboard.py:put()` | Wave 私有数据 `wave_{i}` 在 Wave 完成后没有自动 flush 到 shared，导致 Replanner 读不到上一 Wave 的中间结果 | 在 `wave_complete` 事件 handler 中追加 wave_private → shared 的 merge | P13 |
| **BUG-007** | `federation_circuit.py:call_external()` | 熔断触发后 fallback 到本地 Agent 时，没有更新 circuit_state 的 `last_failure_time`，导致短时间内重复 fallback 触发 | fallback 成功后也更新 `last_success_time`，让熔断器状态正确流转 | P14 |
| **BUG-008** | `plan_memory.py:find_similar()` | pgvector 向量查询在 connection pool 耗尽时 timeout 后返回空列表，没有 retry | 追加 asyncpg pool 健康检查 + 1 次 retry + 降级到 in-memory 后端 | P5 |
| **BUG-009** | `dynamic_node_manager.py:expand_plan()` | `S5 Expand` 时新增的节点 `depends_on` 可能引用已经被 Replanner S4 移除的节点 id | expand 前校验所有 depends_on 节点是否仍在 dag_plan.nodes 中，无效则跳过依赖 | P8 |
| **BUG-010** | `planner_agent.py:supervise_node()` | REFLECTION_HINT 为 None 时 `plan_outputs["reflection_hint"] = None` 写 Blackboard，但 PlanCompiler 读时假设字符串 | PlanCompiler 读 reflection_hint 时追加 `or ""` 兜底 | P11/P18 |

### 9.4 集成测试 Harness

```python
# domain/testing/integration_harness.py — ★ 跨 Phase 集成测试框架 (约 400 行)

class IntegrationTestScenario:
    """Phase 32: 端到端测试场景 — 覆盖从 Query 输入到 Run 完成的完整链路.

    测试矩阵 (settings 组合 × 场景):
    Settings 组合:
      Combo A: Pregel=False, Patch=False, Reflection DB=False, OTel=False  # 纯 Phase 1-24 baseline
      Combo B: Pregel=True,  Patch=False, Reflection DB=False, OTel=False  # Phase 25 only
      Combo C: Pregel=True,  Patch=True,  Reflection DB=False, OTel=False  # Phase 25+30
      Combo D: Pregel=True,  Patch=True,  Reflection DB=True,  OTel=True   # Phase 25-32 full stack

    场景:
      Scenario 1: 线性成功路径 (1 Wave 2 节点)
      Scenario 2: L4 复杂 Plan (4 Wave, 8 节点, 含并行)
      Scenario 3: Replanner S2 Agent 切换 (Wave 1 失败触发)
      Scenario 4: Replanner S4 跳过节点 (依赖节点失败)
      Scenario 5: Replanner S5 动态扩展 (Cognitive Reflection 触发)
      Scenario 6: Federation A2A 跨节点分发 (Phase 26)
      Scenario 7: DeltaCheckpoint 断点续跑 (Phase 17)
      Scenario 8: CausalGraph cond_loop 执行 (Phase 16)
    """

    @pytest.mark.parametrize("combo", ["A", "B", "C", "D"])
    @pytest.mark.parametrize("scenario", range(1, 9))
    async def test_end_to_end(self, combo, scenario):
        """Phase 32: 参数化端到端测试 — 16 个组合覆盖所有 Phase 交互."""
        ...
```

### 9.5 性能回归基准

| 指标 | Phase 1-24 Baseline | Phase 25-32 Target | 测试方法 |
|------|---------------------|-------------------|---------|
| L3 Plan 生成延迟 | <8s | <6s | BenchmarkHarness (Phase 23) |
| 10 节点 Plan 执行延迟 | <45s | <40s | Pregel 并行优化 + Federation 分发 |
| SupervisorLoop 决策延迟 | <3s/迭代 | <2.5s/迭代 | Cognitive Reflection + 经验注入 |
| PlanCompiler 四校验延迟 | <2s | <1.5s | 增量校验 (Phase 30 Patch 后只校验受影响节点) |
| DagPlanPatch 应用延迟 | N/A (Phase 30 新增) | <100ms | 原子操作, 无 LLM 调用 |
| OTel Span 开销 | N/A (Phase 28 新增) | <5% CPU 开销 | 生产环境压测 |

### 9.6 文档同步计划

| 文档类型 | 当前状态 | Phase 32 行动 |
|---------|---------|-------------|
| CFDCHA 架构总览 | notes/ 分散 5 个 md | 生成 `docs/ARCHITECTURE.md` 统一架构说明（Phase 1-32 全链路） |
| Settings Reference | 分散在 5 个 notes | 生成 `docs/SETTINGS_REFERENCE.md`，表格形式列出所有开关的 phase/priority/default/dependency/risk/rollback |
| API Reference | FastAPI openapi.json 自动生成 | Phase 31 orval 自动生成前端 types，后端追加 `docs/api/v4.yaml` |
| Entities Reference | 分散在各 phase notes | 生成 `docs/ENTITIES.md`，列出 DagPlan/DagNode/CausalGraph/PlanTree/DagPlanPatch 等所有领域实体的字段说明 |
| Frontend Dev Guide | 缺失 | 生成 `frontend/docs/DEV_GUIDE.md`，说明 stores 组织/SSE 消费/orval 代码生成 |
| Protocol Reference | 分散在 Phase 24 notes | 生成 `docs/PROTOCOLS.md`，统一说明 A2A 1.0 / MCP v1.0 / AG-UI 协议对齐 |
| Phase 实施记录 | 分散在 5 个 notes | 本文件 `20261031-2-CFDCHA-v4...md` 即为 Phase 25-32 的实施记录 |

### 9.7 新增/修改文件清单

| 文件 | 类型 | 行数增量 |
|------|------|---------|
| `config/settings_priority.py` | **新增** | ≈80 |
| `domain/testing/integration_harness.py` | **新增** | ≈400 |
| `docs/ARCHITECTURE.md` | **新增** | ≈300 |
| `docs/SETTINGS_REFERENCE.md` | **新增** | ≈200 |
| `docs/ENTITIES.md` | **新增** | ≈250 |
| `docs/PROTOCOLS.md` | **新增** | ≈150 |
| `frontend/docs/DEV_GUIDE.md` | **新增** | ≈150 |
| BUG-001~BUG-010 对应文件 | 修改各模块 | ≈200 累计修复 |

---

## 十、实施时间线与里程碑

### 10.1 Phase 25–32 推荐实施顺序

```
Week  1- 2:  Phase 25 — LangGraph Pregel 原生执行融合 (后端核心, 无前端依赖)
Week  3- 4:  Phase 28 — OTel 全链路追踪 (后端基础, 前端 Phase 31 消费)
Week  5- 6:  Phase 27 — Reflection Database (后端, 增强规划质量)
Week  7- 8:  Phase 30 — DagPlanPatch 全链路统一 (后端, 消除并发隐患)
Week  9-10:  Phase 29 — Cognitive Reflection + Plan Mutation (后端)
Week 11-12:  Phase 26 — A2A 1.0 标准对齐 + FederationDispatcher (后端 + 协议层)
Week 13-14:  Phase 31 — 前端 V3 可视化控制台 (前端, 依赖 Phase 25/26/28 后端 API)
Week 15-16:  Phase 32 — 生产级集成 + Bug 修复 + 性能回归 + 文档统一 (全栈)
```

### 10.2 每 Phase 完成标准（Definition of Done）

| Phase | DoD 检查项 |
|-------|-----------|
| **25** | ✅ `enable_pregel_execution=False` 时原生产链路零行为变化 ✅ `enable_pregel_execution=True` 时 L3 场景成功率 ≥ Phase 1-24 baseline ✅ BenchmarkHarness (Phase 23) L3 场景回归测试全通过 ✅ DagExecutorV2 标记为 fallback，加 deprecation warning |
| **26** | ✅ `enable_a2a_standard=False` 时自定义 a2a.py 零行为变化 ✅ `enable_a2a_standard=True` 时 Federation A2A 节点发现 + Task Card 提交全链路 ✅ `enable_federation_plan_dispatch=True` 时 Wave 级跨 Engine 分发成功率 ≥ 90% |
| **27** | ✅ PlanMemory.find_similar() 和 ReflectionDatabase.get_execution_experience() 互不干扰 ✅ Run 结束自动存储经验到 PostgreSQL ✅ experience_prompt_injection 开关关闭时 NativeLLMPlanner 零行为变化 |
| **28** | ✅ `enable_otel_full_chain=True` 时 SupervisorIteration/Wave/Node/Replanner/Reflection 五层 Span 完整 ✅ event_bus 携带 trace context 时消费方 Span 可关联到父 Span ✅ OTel Span 开销 < 5% CPU（生产压测） |
| **29** | ✅ `enable_cognitive_reflection=False` 时 Phase 18 SelfReflection 零行为变化 ✅ CognitiveReflection 产出 DagPlanPatch 时 PlanCompiler 四校验 + DagPlanPatchApplicator 冲突检测通过 ✅ auto_apply_patch=False 时只产出信号，不修改 Plan |
| **30** | ✅ `enable_patch_unification=False` 时 Replanner S1-S5 原行为保持 ✅ `enable_patch_unification=True` 时所有 Plan 修改点无直接 mutate DagPlan 的代码（lint 检查） ✅ DagPlanPatchApplicator 冲突检测 100% 覆盖 Replanner/BatchReplanner/DynamicNodeManager/CognitiveReflection |
| **31** | ✅ orval 从后端 OpenAPI 自动生成 TS 类型，无手写 API 类型 ✅ DagCanvas + SupervisorTimeline + PlanDiff 三组件功能可用（Playwright E2E 通过） ✅ Phase 25/26/28 后端 API 端点全部有前端消费 |
| **32** | ✅ BUG-001~BUG-010 全部修复 + pytest 覆盖 ✅ IntegrationTestScenario 16 组合（4 settings combo × 8 场景）全通过 ✅ 性能基准满足 Phase 9.5 表中 Target 指标 ✅ docs/ARCHITECTURE.md + SETTINGS_REFERENCE.md + ENTITIES.md + PROTOCOLS.md 四文档完整 |

### 10.3 风险与缓解

| 风险 | 影响 Phase | 概率 | 缓解措施 |
|------|-----------|------|---------|
| LangGraph 1.2 StateGraph.compile() 与自定义 DagPlan/CausalGraph 映射不完整 | P25 | 中 | PlanCompiler 中写独立 StateGraphBuilder，mapping 失败自动 fallback 到 native 路径 |
| A2A 1.0 JSON-RPC 2.0 与自定义消息字段冲突 | P26 | 低 | 通过 extensions 字段隔离自定义扩展；保留 settings.enable_a2a_standard 开关随时回滚 |
| CognitiveReflection LLM 产出不合理 DagPlanPatch | P29 | 高 | Patch 置信度 threshold≥0.7 才应用 + PlanCompiler 四校验强验证 + auto_apply 默认 False |
| DagPlanPatch 统一后 Replanner 行为变化 | P30 | 中 | enable_patch_unification 默认 False + 逐 S1-S5 开关独立测试 + 保留原代码路径可回滚 |
| Phase 31 前端 G6/D3 学习曲线 | P31 | 低 | 引入 G6 轻量版本 + Vite 异步加载 + 先做 mock API 开发 |
| 跨 Phase settings 组合未覆盖 | P32 | 中 | IntegrationTestScenario 4×8 矩阵 + validate_settings_combo() 运行时校验 |

---

## 十一、CFDCHA v3 → v4 演进总结

### 11.1 技术栈对齐验证

| 要求 | 验证 | 结论 |
|------|------|------|
| LangGraph ≥1.2 后端优先 | Phase 25 Pregel 融合、Phase 22 PlanTree subgraph 编译、Phase 24 OTel integration | ✅ 后端核心执行引擎 |
| LangChain ≥0.3 | Phase 6 NativeLLMPlanner、Phase 19 PlanCompiler LLM Gateway、Phase 29 CognitiveReflector | ✅ LLM 调用层统一 |
| DeepAgents Adapter | Phase 4 deepagents_adapter.py 已有，Phase 25 PregelExecutor 可委托 | ✅ 多 Agent 兜底路由 |
| TypeScript ≥5.6 前端必选 | Phase 31 全部组件 TS，orval 自动生成类型 | ✅ 类型安全 |
| Vue 3.4+ 前端必选 | Phase 31 RunDetailPage / DagCanvas / SupervisorTimeline 全部 Composition API | ✅ 响应式架构 |

### 11.2 重复性冲突检测结果

| 检测维度 | 候选重复 | 已有实现 | 结论 |
|---------|---------|---------|------|
| Wave 执行器 | LangGraph Pregel vs DagExecutorV2 | DagExecutorV2 (Phase 4) | **P25 融合而非替代**：Pregel 原生执行 + DagExecutorV2 fallback，通过 settings 切换 |
| Plan Patch | Replanner 直接 mutate vs DagPlanPatch | DagPlanPatch (Phase 12 BatchReplanner) | **P30 统一入口**：所有模块改为构建 DagPlanPatch → PatchApplicator.apply()，消除重复 |
| A2A 协议 | 自定义消息格式 vs LF A2A 1.0 | a2a.py (Phase 24) | **P26 对齐标准**：自定义格式通过 extensions 字段保留，标准协议优先对外 |
| 反思层 | Phase 18 SelfReflection vs Phase 29 CognitiveReflection | SelfReflection (Phase 18) | **P29 深化而非替代**：Phase 18 QuantitativeEvaluator 保留，CognitiveReflector 增强 Qualitative 层产出 Patch |
| OTel | Phase 24 otel_middleware vs Phase 28 RunTracer | otel_middleware.py (Phase 24) | **P28 扩展覆盖**：otel_middleware 保留 Agent 级 Span，RunTracer 新增 SupervisorLoop/Wave/Node/Replanner/Reflection Span |
| 前端可视化 | Phase 31 G6/D3 vs 现有 Element Plus | Phase 1-24 Element Plus 组件 | **保留+新增**：现有 Agent 管理 / Plan 列表组件保留，新增 DagCanvas / SupervisorTimeline / PlanDiff 三组件 |

### 11.3 Phase 25–32 新增实体汇总

```
Phase 25 (Pregel 融合):
  PregelCompiledPlan, PregelExecutionResult, WaveStreamingResult, PregelExecutionContext

Phase 26 (A2A 标准 + FederationDispatcher):
  A2ATaskCard, A2AAgentCard, A2AEvent, FederationPlanDispatcher, FederationWaveDispatchResult, FederationSubPlanDispatchResult, RemoteWaveRoute

Phase 27 (Reflection Database):
  ReflectionDatabase, RunExperience, WaveExecutionRecord, ReplannerDecisionLog, AntiPatternWarning

Phase 28 (OTel 全链路):
  OTelTraceContext, RunTracer, SpanContext, TraceLink, TraceMetadata

Phase 29 (Cognitive Reflection):
  CognitiveReflectionResult, ReflectionContext (含 suggested_plan_patch: DagPlanPatch | None)

Phase 30 (Patch 统一):
  DagPlanPatch V2 扩展 (source, reasoning, estimated_impact), PatchConflictError, ConflictResult, DagPlanPatchApplicator

Phase 31 (前端 V3):
  DagPlanViewModel, CausalGraphViewModel, SupervisorIterationViewModel, PlanTreeViewModel, PlanDiffResult, BlackboardSnapshotViewModel

Phase 32 (生产集成):
  SettingsMeta, SETTINGS_PRIORITY_MATRIX, IntegrationTestScenario, PerformanceBaseline
```

### 11.4 后端新增/修改文件汇总（Phase 25–32）

```
# === Phase 25 ===
domain/dynamic/services/pregel_executor.py              ★ 新增 ≈300
domain/dynamic/services/plan_compiler.py                追加 compile_to_pregel() ≈200
domain/entities/supervisor.py                          追加 compiled_pregel_plan ≈30
domain/entities/causal.py                              追加 to_state_graph_builder() ≈100
domain/dynamic/services/planner_agent.py                改造 _exec_node 支持 Pregel ≈80
domain/dynamic/services/dag_exec_v2.py                  标记为 fallback ≈20
config/settings.py                                      追加 Phase 25 开关 ≈20

# === Phase 26 ===
protocol/a2a_standard.py                                ★ 新增 ≈500
protocol/a2a_agent_card.py                             ★ 新增 ≈150
domain/dynamic/services/federation_plan_dispatcher.py   ★ 新增 ≈400
domain/dynamic/services/planner_agent.py                追加 FederationDispatcher 集成 ≈60
infrastructure/federation/gateway.py                    追加 A2A Agent Card discovery ≈80
config/settings.py                                      追加 Phase 26 开关 ≈25

# === Phase 27 ===
domain/dynamic/services/reflection_database.py          ★ 新增 ≈450
domain/dynamic/services/plan_compiler.py                追加 anti_pattern_detector ≈100
domain/dynamic/services/llm_native_planner.py          追加 experience_context 参数 ≈60
config/settings.py                                      追加 Phase 27 开关 ≈15

# === Phase 28 ===
infrastructure/observability/otel_trace.py              ★ 新增 ≈350
infrastructure/event_bus/pg_event_bus.py                追加 trace_context 参数 ≈60
domain/dynamic/services/planner_agent.py                每个节点加 OTel Span ≈100
domain/dynamic/services/pregel_executor.py              追加 OTel Span ≈60
domain/dynamic/services/self_reflection.py              追加 OTel Span ≈30
config/settings.py                                      追加 Phase 28 开关 ≈20

# === Phase 29 ===
domain/dynamic/services/self_reflection.py              追加 CognitiveReflectionResult + reflect_with_mutation() ≈250
domain/dynamic/services/planner_agent.py                Supervisor 集成 CognitiveReflection ≈80
domain/prompts/llm_native_planner_prompts.py            追加 REFLECTION_PROMPT_V2 ≈80
config/settings.py                                      追加 Phase 29 开关 ≈20

# === Phase 30 ===
domain/dynamic/services/patch_applicator.py             ★ 新增 ≈250
domain/entities/dag_plan_patch.py                      追加 source/reasoning/estimated_impact ≈40
domain/dynamic/services/replanner.py                    S1-S4/S5 改为返回 DagPlanPatch ≈120
domain/dynamic/services/dynamic_node_manager.py         改为构建 DagPlanPatch ≈80
domain/dynamic/services/batch_replanner.py              统一走 applicator.apply() ≈40
domain/dynamic/services/planner_agent.py                Supervisor ADAPT 走 Patch ≈50
config/settings.py                                      追加 Phase 30 开关 ≈15

# === Phase 32 ===
config/settings_priority.py                            ★ 新增 ≈80
domain/testing/integration_harness.py                   ★ 新增 ≈400
domain/testing/bug_fixes/                               ★ 修复 BUG-001~BUG-010 ≈200
docs/ARCHITECTURE.md                                    ★ 新增 ≈300
docs/SETTINGS_REFERENCE.md                              ★ 新增 ≈200
docs/ENTITIES.md                                        ★ 新增 ≈250
docs/PROTOCOLS.md                                       ★ 新增 ≈150
```

### 11.5 预期收益

| 维度 | Phase 1-24 现状 | Phase 25-32 预期 | 提升 |
|------|----------------|-----------------|------|
| **执行引擎** | 自研 DagExecutorV2，Wave 级别并行 + checkpoint | LangGraph Pregel 原生执行，原生 checkpoint/resume + streaming token output | Wave 执行延迟 -10%，支持 subgraph 嵌套 |
| **跨节点能力** | FederationRouter 节点级 RPC，自定义 a2a.py | FederationDispatcher Wave 级 Plan 分发，LF A2A 1.0 标准协议 | 可与任何 A2A Agent 互通 |
| **规划闭环** | PlanMemory query→plan 检索，无执行经验回流 | Reflection Database 三层存储 + 经验注入 Prompt | 相似场景规划质量 +20% |
| **反思能力** | 规则层 + LLM 决策层，只能改决策 | 规则层 + LLM 决策层 + Plan Mutation 层，可直接产出 DagPlanPatch | 反思→Plan 直接生效 |
| **并发安全** | Replanner/DynamicNodeManager 各自 mutate DagPlan | 全链路 DagPlanPatch 原子操作，PatchApplicator 冲突检测 | 消除 Plan 并发修改隐患 |
| **可观测性** | Agent 级 Span，event_bus 无 trace context | Run→Supervisor→Wave→Node→Replanner→Reflection 六层 Span 全链路 | 生产问题秒级定位 |
| **前端可视化** | 文本展示 DagPlan，无 PlanTree/SupervisorTimeline | G6/D3 驱动交互式画布 + D3 时间线 + Plan Diff 对比 | Agent 行为透明化 |
| **生产治理** | 25+ 开关无优先级，10+ 隐含 bug，无跨 Phase 测试 | P0/P1/P2 优先级矩阵，BUG-001~010 修复，16 组合端到端测试 | 上线信心提升 |

---

## 附录 A：与 Phase 1-24 Notes 交叉引用

| Phase | 本文档章节 | 参考的已有 Notes | 核心关联 |
|-------|-----------|-----------------|---------|
| 1-10 | §零·基线盘点 | `20261030-1-多Agent动态编排与自主规划融合升级方案.md` | 复杂度双轨、三层 Agent 选择、Replanner S1-S4/S5 |
| 11-17 | §零·基线盘点 | `20261031-1-深层演进实施方案.md` | SupervisorLoop、BatchReplanner、TieredBlackboard、DeltaCheckpoint |
| 18-24 | §零·基线盘点 | `20261101-1-SelfReflect-PlanCompiler-ManifestV2-PlanTree-CostAware-协议对齐.md` | SelfReflection、PlanCompiler、PlanTree、A2A/MCP 协议对齐 |
| 25 | §二 | — (本文件原创) | Pregel 融合 |
| 26 | §三 | `20261101-1` Phase 24 A2A 基础 | LF A2A 1.0 深度对齐 |
| 27 | §四 | `20261030-1` Phase 5 PlanMemory | Reflection Database 深化 |
| 28 | §五 | `20261101-1` Phase 24 otel_middleware | OTel 全链路扩展 |
| 29 | §六 | `20261031-1` Phase 18 SelfReflection | Cognitive Reflection 深化 |
| 30 | §七 | `20261031-1` Phase 12 BatchReplanner DagPlanPatch | 全链路 Patch 统一 |
| 31 | §八 | — (本文件原创) | 前端 V3 全新组件 |
| 32 | §九 | — (本文件原创) | 生产治理 + Bug 修复 + 文档统一 |

## 附录 B：Settings 开关完整优先级表（Phase 1–32 全量）

> Phase 1–24 已在各 Phase notes 中定义，此处列出 Phase 25–32 新增的全部开关及其优先级、依赖、默认值、风险评估。Phase 32 将生成 `docs/SETTINGS_REFERENCE.md` 作为权威单一来源。

| Phase | 开关名 | Priority | Default | 依赖 | 风险 | Rollback |
|-------|--------|----------|---------|------|------|----------|
| 25 | enable_pregel_execution | P0 | False | — | 核心执行引擎切换 | 关闭→DagExecutorV2 |
| 25 | pregel_stream_tokens | P2 | False | enable_pregel_execution | event_bus 压力增大 | 关闭→无 stream |
| 25 | pregel_checkpoint_mode | P2 | delta_v2 | enable_pregel_execution | checkpoint 格式不同 | langgraph_native |
| 25 | pregel_subgraph_merge_enabled | P1 | True | enable_pregel_execution | PlanTree 子计划合并失败 | 关闭→独立执行 |
| 26 | enable_a2a_standard | P0 | False | — | 协议层切换 | 关闭→自定义 a2a.py |
| 26 | enable_federation_plan_dispatch | P1 | False | enable_a2a_standard | 跨节点分发失败 | 关闭→FederationRouter |
| 26 | federation_dispatch_strategy | P2 | auto | enable_federation_plan_dispatch | 策略选择不当 | capability |
| 26 | federation_a2a_task_timeout_s | P2 | 300 | enable_a2a_standard | 超时过长 | 60 |
| 27 | enable_reflection_database | P1 | False | — | 经验注入噪声 | 关闭→PlanMemory 独立 |
| 27 | reflection_db_prompt_injection_enabled | P2 | False | enable_reflection_database | prompt 过长 | 关闭→不注入 |
| 28 | enable_otel_full_chain | P1 | False | enable_otel | Span 开销 | 关闭→otel_middleware 基础 |
| 28 | otel_trace_event_bus_enabled | P2 | False | enable_otel_full_chain | 事件体积增大 | 关闭→无 trace context |
| 29 | enable_cognitive_reflection | P0 | False | — | 不合理 DagPlanPatch | 关闭→SelfReflection |
| 29 | cognitive_reflection_patch_confidence_threshold | P2 | 0.7 | enable_cognitive_reflection | 阈值过低/过高 | 0.8 |
| 29 | cognitive_reflection_auto_apply_patch | P2 | False | enable_cognitive_reflection + enable_patch_unification | 自动应用风险 | 关闭→只产出信号 |
| 30 | enable_patch_unification | P0 | False | enable_pregel_execution | 强制 PatchApplicator | 关闭→直接 mutate |
| 30 | patch_conflict_strategy | P2 | abort | enable_patch_unification | 冲突处理策略 | merge_last_wins |
| 30 | patch_auto_recompile_pregel | P2 | True | enable_patch_unification | Patch 后重编译 | 关闭→手动触发 |
| 31 | enable_v3_console | P2 | False | enable_otel_full_chain | 前端加载增大 | 关闭→旧版控制台 |
| 32 | enable_regression_test | P2 | False | — | 测试耗时 | 关闭→手动测试 |