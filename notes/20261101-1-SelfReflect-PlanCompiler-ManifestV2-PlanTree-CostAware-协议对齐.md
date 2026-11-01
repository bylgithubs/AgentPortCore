# AgentPortCore 长期演进实施方案（Phase 18–24：自反思·计划编译·能力契约·递归子计划·生产加固·生态对齐）

> **文档定位**：承接 `20261030`（Phase 1–5）、`20261031-1`（Phase 6–10）、`20261031-2`（Phase 11–17 SupervisorLoop + BatchReplanner + TieredBlackboard + CausalGraph + DeltaCheckpoint）**全部已落地能力**，以 2026 年主流多 Agent 平台最新实践（LangGraph 2.0 Subgraph Compilation / CrewAI Crew+Flow 双轨统一 / AutoGen v0.4 Event-Driven Handoff / AWS Agents SDK Plan Reviewer / MetaGPT 结构化 SOP Contract / Temporal Durable Workflow）为对标，完成 AgentPortCore 从「能规划执行」→「能编译验证执行」→「能反思学习优化」→「能与外部生态互操作」的第四阶段跃迁。
>
> **去重声明**：Phase 1–17 代码已全部落地并在生产链路运行（`planner_agent.py`、`batch_replanner.py`、`tiered_blackboard.py`、`federation_circuit_v2.py`、`dynamic_execution_mode.py`、`causal.py`、`delta_store.py` 均已存在）。本方案 **零重复 Phase 1–17 内容**，Phase 编号从 **18** 开始。所有改动均为增量式，**不破坏现有生产链路**，新 Settings 开关默认值全部为 False。
>
> **技术栈锁定**：后端 LangGraph ≥0.2.6 + LangChain ≥0.3 + DeepAgents Adapter + Pydantic ≥2.8 + asyncpg；前端 TypeScript ≥5.6 + Vue 3.4+ + Pinia 2.2+ + Vite 6+ + Element Plus 2.8+。后端优先级 > 前端，整体性 > 局部性。

---

## 零、基线盘点与去重矩阵

### 0.1 Phase 1–17 落地状态（全 ✅）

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
| 14 | **FederationCircuit v2 Agent 粒度熔断** | ✅ | `federation_circuit_v2.py` |
| 15 | **DynamicExecutionMode 运行时自适应** | ✅ | `dynamic_execution_mode.py` |
| 16 | **CausalGraph 因果图实体 + 循环检测** | ✅ | `causal.py` |
| 17 | **DeltaCheckpoint v2 Durable Execution** | ✅ | `delta_store.py` |

### 0.2 本方案新增能力域（Phase 18–24）

| Phase | 能力域 | 对标平台 | 解决的核心问题 |
|-------|--------|---------|---------------|
| **18** | **Self-Reflection Loop（自反思循环）** | AWS Agents SDK Plan Reviewer / CrewAI Reflection Crew | MetaCognition 只有定量统计（成功率/失败率），缺乏语义级反思——Planner 无法"从执行中学习假设被打破" |
| **19** | **Plan Compiler（显式计划编译器）** | LangGraph 2.0 Subgraph Compilation / Temporal Workflow Compiler | NativeLLMPlanner 直接生成 JSON → 简单解析 → 拓扑排序，缺乏结构化校验 + 优化（wave 并行度、成本估算、延迟优化） |
| **20** | **Agent Manifest V2（结构化能力契约）** | OpenAI AgentKit Contract / AutoGen Agent Description Schema | Agent 能力描述在 `description` 自由文本中，Replanner S2 用关键词匹配 → 无结构化能力 Schema，机器无法精确消费 |
| **21** | **Capability-Aware Replanner + Direct Handoff** | AutoGen v0.4 AgentChat Handoff / LangGraph Send() | Replanner 策略选择不看真实能力图谱，Agent 间只能通过 Planner 规划好的 DAG 顺序调度，无法运行时直接 handoff |
| **22** | **Plan Tree（递归子计划嵌套）** | LangGraph Subgraph / CrewAI Nested Flow | DagPlan 扁平 DAG，SubAgent 通过 thread_id 关联但不纳入父计划统一视图，无法统一执行/持久化/回放 |
| **23** | **生产级加固（Fault Injection + Cost-Aware + Replay Test）** | Temporal Testing Framework / LangSmith Eval | 缺乏故障注入测试、成本感知执行、计划回放对比——生产环境稳定性无法量化评估 |
| **24** | **可观测性与协议对齐（Visualization + Benchmark + A2A/MCP/AG-UI）** | Dify Visual Canvas / OpenAPI Agent Protocol | 前端缺乏 Plan Diff / Timeline / Live Blackboard Inspector，缺乏 A/B Plan 对比基准，协议层需要与主流 Agent 平台互操作 |

### 0.3 重复性冲突检测

| 候选能力 | 已有实现判定 | 结论 |
|---------|------------|------|
| Self-Reflection | Phase 9 MetaCognition（纯定量统计，无 LLM 反思） | **P18 叠加而非替代**：MetaCognition 是快速规则层（高频路径，零 LLM 开销），Self-Reflection 是语义反思层（低频分支，需 `enable_reflection_loop=True`）。双层决策架构，统一入口。 |
| Plan 优化 | Phase 12 BatchReplanner 只做"重规划"不做"编译优化" | **P19 完全新增**：Plan Compiler 独立于 Replanner，在 NativePlanner 输出 JSON 之后、Supervisor 循环启动之前的 **编译阶段** 介入，做校验 + 优化 + 向 LangGraph StateGraph 编译。 |
| Agent 能力匹配 | Phase 4 capability_graph.py（运行时注册 + 语义相似度） | **P20 结构化升级**：保留 capability_graph.py，新增 Manifest V2 让其能自动从结构化能力抽取节点和边。Replanner S2 同时支持"结构化精确匹配"和"语义相似度回退"双路。 |
| Direct Handoff | 已有 BaseAgent 内部 tool handoff（`build_handoff_tools`） | **P21 运行时升级**：现有 handoff 是 Agent 内部 Tool 调用，新 Direct Handoff 是**绕过 Planner 规划**的运行时直接路由，两者并存。 |
| SubAgent 嵌套 | `base.py` 的 SubAgent + thread_id 关联 | **P22 Plan Tree 统一**：Plan Tree 将 SubAgent 嵌套计划纳入父 Plan 统一视图，统一持久化、统一回放。现有 SubAgent 机制作为 Plan Tree 的执行引擎保留。 |
| 成本控制 | TokenGovernor（Phase 5，只管总量） | **P23 按 wave 预算分配**：TokenGovernor 保留为总量硬限制，CostAware 作为 Supervisor 每轮决策时的 **wave 级预算分配器**，两者不冲突。 |
| 回放 | Phase 17 DeltaCheckpoint 能存但不能自动回放对比 | **P23 RegressionTest 完全新增**：DeltaCheckpoint 是存储层，RegressionTest 是测试框架——用 baseline Run 的 Checkpoint 回放新 Planner 产出，自动对比结果差异。 |
| 协议层 | `protocol/a2a.py` + `protocol/mcp_server.py` 已有骨架 | **P24 深化**：统一 A2A 消息 Schema + MCP Agent 自动注册 + AG-UI 序列化格式，不替换现有协议实现。 |

### 0.4 统一技术栈声明

后端（不可变）：
```
LangGraph ≥0.2.6  —— SupervisorLoop + PlanTree Subgraph + WhileLoop
LangChain ≥0.3    —— LLM Gateway + Tool Chain
DeepAgents Adapter —— 多模态 LLM 兜底路由
Pydantic ≥2.8     —— Entity/Manifest Schema 验证
asyncpg + PostgreSQL —— 主存储 + pgvector + DeltaCheckpoint
Redis（可选）     —— Rate Limiting + 分布式熔断同步 + GraphRegistry Backend
```

前端（不可变）：
```
TypeScript ≥5.6  —— 类型安全，API Schema 从后端 OpenAPI 自动生成
Vue 3.4+         —— Composition API + reactive，适配 SupervisorLoop 响应式状态
Pinia 2.2+       —— Supervisor Store + Blackboard Store + Replanner Store
Vite 6+          —— HMR + 构建
Element Plus 2.8+ —— UI 组件库
AntV G6 / D3.js —— CausalGraph / PlanTree 可视化（轻量引入）
```

设计原则重申：
```
1. 后端 > 前端：后端每 Phase 完成骨架后再适配前端
2. 整体性 > 局部性：Phase 18 同时改造 MetaCognition + NativeLLMPlanner + SupervisorLoop + Replanner
3. 开关默认 False：所有新 Settings 开关默认 False，生产链路零行为变化
4. 增量式扩展：不修改 Phase 1-17 的已有代码结构，只追加新模块和新接口
5. 向后兼容：AgentManifest V2 提供 fallback_to_v1()，未升级的 Agent 自动适配
```

---

## 一、总体架构演进：CFDCHA v2 → v3（编译+反思+契约+嵌套）

### 1.1 CFDCHA v2 回顾（已落地 Phase 1–17）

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
│  DagPlanBuilderV2 / CausalGraph (P16) │ JSON → DagPlan → 拓扑排序 → Waves
└─────────────────┬───────────────────┘
                  │
                  ▼
┌─────────────────────────────────────────────────────────────┐
│  PlannerAgent SupervisorLoop (Phase 11)                      │
│  state_node → plan_node → exec_node → supervise_node          │
│                                    ↓                         │
│                              REPLAN → BatchReplanner (P12)    │
│                              ADAPT → plan_node 重新规划        │
│                              FINISH → finalize_node           │
└─────────────────┬───────────────────────────────────────────┘
                  │
                  ▼
┌─────────────────────────────────────────────────────────────┐
│  DagExecutorV2 (P4/P7/P8) + TieredBlackboard (P13) + Federation (P14) │
│  ISOLATED / COLLABORATIVE / FEDERATED / HANDOFF / CONDITIONAL │
│  动态 ExecutionMode (P15) + MetaCognition (P9) + DeltaCheckpoint (P17) │
└─────────────────────────────────────────────────────────────┘
```

### 1.2 CFDCHA v3（Phase 18–24 目标）

在 v2 完整链路上，插入三个新层 + 一个统一化改造：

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
│  ★ Layer B: Plan Compiler (Phase 19 — 新增)                    │
│                                                                │
│  PlannerOutput → PlanValidation → PlanOptimization → LangGraph Compilation │
│  四校验：拓扑合法 / 因果有序 / 能力匹配 / 安全合规                     │
│  三优化：Wave 并行度 / 成本估算 / 延迟预估                              │
│  输出：CompiledPlan (比 DagPlan 多 metadata + 预估指标 + LangGraph 编译结果) │
└─────────────────┬───────────────────────────────────────────┘
                  │ CompiledPlan
                  ▼
┌─────────────────────────────────────────────────────────────┐
│  ★ Layer C: Self-Reflection Loop (Phase 18 — 新增)             │
│                                                                │
│  ┌─────────────────────────────────────────────────────────┐  │
│  │ PlannerAgent SupervisorLoop (Phase 11 — 增强)            │  │
│  │  state → plan → exec → supervise → ★ reflect → gate     │  │
│  └─────────────────────────────────────────────────────────┘  │
│                                                                │
│  Reflector 分层决策：                                            │
│  Layer C1: QuantitativeEvaluator (Phase 9 MetaCognition 复用) — 规则层，零开销 │
│  Layer C2: QualitativeReflector (Phase 18 新增) — LLM 语义反思层     │
│                                                                │
│  反思信号写 Blackboard.shared 层，下次 Planner 调用时注入 Reflection Context │
└─────────────────┬───────────────────────────────────────────┘
                  │
                  ▼
┌─────────────────────────────────────────────────────────────┐
│  ★ Layer D: Plan Tree (Phase 22 — 新增) + Direct Handoff (P21) │
│                                                                │
│  DagPlan → PlanTree (父 Plan + 嵌套子 Plan)                    │
│  Direct Handoff: Agent 运行时遇到计划外情况 → 绕过 Planner 直接路由 │
│  Plan Tree 统一执行 / 统一持久化 / 统一 DeltaCheckpoint / 统一回放 │
└─────────────────┬───────────────────────────────────────────┘
                  │
                  ▼
┌─────────────────────────────────────────────────────────────┐
│  Layer E: 生产加固 (Phase 23) + 协议对齐 (Phase 24)            │
│                                                                │
│  Fault Injection + Cost-Aware Wave 预算 + Replay RegressionTest │
│  Plan Visualization + Timeline + Benchmark Harness              │
│  A2A 统一 Schema + MCP Agent 自动注册 + AG-UI 序列化            │
└─────────────────────────────────────────────────────────────┘
```

### 1.3 核心实体演进总览

```
Phase 1-10: DagNode / DagPlan / PlanStep
Phase 11-17: DagPlanPatch / CausalGraph / PlannerAgentSupervisorState / RunDelta
Phase 18:    ReflectionDecision / WaveReflection
Phase 19:    CompiledPlan / PlanValidationReport / PlanOptimizationReport
Phase 20:    AgentManifestV2 / CapabilitySpec / AgentInputSchema / AgentOutputSchema
Phase 21:    CapabilityMatchResult / DirectHandoffRequest
Phase 22:    PlanTreeNode / PlanTree / PlanDeltaTree
Phase 23:    FaultScenario / PlanRegressionReport / WaveBudget
Phase 24:    PlanDiff / BenchmarkResult
```

---

## 二、Phase 18 — Self-Reflection Loop（自反思循环）

### 2.1 问题诊断

Phase 9 `meta_cognition.py` 已实现 Wave 级评估：
- 规则层：fail_rate ≥ 80% → replan；skip_rate ≥ 70% → hitl
- LLM 层（可选）：传入 Blackboard 摘要 + 失败节点摘要 → LLM 返回决策

**核心缺陷**：
1. **只看统计不看语义**：fail_rate 80% 可能是 Agent 选错了（"让 DeepResearcher 做法律合同审核"），也可能是上游条件表达式写死了（`enable_llm_conditional=False` 时的 Phase 7 降级路径）。统计层面无法区分。
2. **反思信号不回流 Planner**：MetaCognition 返回 `replan` 决策后，BatchReplanner 介入，但新的 Planner 调用（ADAPT 分支重新规划）**不会携带反思上下文**——Planner 不知道"前一次规划中让 X Agent 做 Y 任务导致了 Z 失败"。
3. **无假设追踪**：Planner 做了一个假设（"这个查询复杂度是 L2，三个节点足够"），执行中发现实际复杂度是 L4。当前 SupervisorLoop 检测到这一点只能触发 ADAPT 重新规划，但**不会显式标记"原假设被打破"**。

### 2.2 架构设计：QualitativeReflector

**核心原则**：与 Phase 9 MetaCognition 形成双层决策架构——MetaCognition 保留为快速规则层（高频路径，零 LLM 开销），QualitativeReflector 作为语义反思层（低频分支，仅在 MetaCognition 无法判定或需要深入分析时触发）。

```python
# domain/dynamic/services/self_reflection.py — 新增 (约 350 行)

class WaveReflection(BaseModel):
    wave_index: int
    total_nodes: int
    success_count: int
    failed_count: int
    skipped_count: int
    assumption_broken: bool = False          # 原 Planner 假设是否被打破
    assumption_description: str = ""         # 哪个假设被打破
    agent_mismatch_detected: bool = False     # Agent 是否选错
    mismatched_node_ids: list[str] = []        # 哪些节点的 agent 选错了
    bottleneck_node_ids: list[str] = []        # 瓶颈节点（延迟/失败率）
    plan_structure_flawed: bool = False       # Plan 整体结构是否有问题
    suggested_adaptation: str = ""             # 自然语言建议
    confidence: float = 0.0                   # 反思置信度 (0.0-1.0)
    reflection_strategy: Literal[
        "quantitative",          # Phase 9 规则层单独输出
        "qualitative_llm",       # Phase 18 LLM 反思层输出
        "mixed",                 # 双层联合输出
    ] = "mixed"

class SelfReflectionService:
    """Phase 18: 自反思服务 — 双层决策架构.

    Layer 1: QuantitativeEvaluator — 复用 Phase 9 MetaCognitionService 规则层
    Layer 2: QualitativeReflector — 新增 LLM 语义反思层 (enable_reflection_loop=True 时触发)

    触发时机: SupervisorLoop 的 supervise_node 之后、gate 分支之前。
    反思信号写入 Blackboard.shared 层，下次 plan_node 调用时注入。
    """

    async def reflect_after_wave(
        self,
        plan: DagPlan,
        wave_index: int,
        wave_progress: WaveProgress,              # Phase 9 已有
        blackboard: TieredBlackboard,             # Phase 13 已有
        session: ExecutionSession | None = None,
        ctx: dict[str, Any] | None = None,
    ) -> WaveReflection:
        # ── Layer 1: QuantitativeEvaluator (Phase 9 复用) ──
        quantitative = await self._quantitative.evaluate_after_wave(
            plan, wave_index, wave_progress
        )

        # 如果 Phase 9 规则层已经有高置信度决策，直接返回，跳过 LLM 层
        if quantitative.confidence >= 0.9 and quantitative.action != "continue":
            return self._build_from_quantitative(quantitative, wave_index, wave_progress)

        # ── Layer 2: QualitativeReflector (Phase 18 新增) ──
        try:
            from agentportcore.engine.config.settings import get_settings
            settings = get_settings()
        except Exception:
            settings = None

        if settings is None or not getattr(settings, "enable_reflection_loop", False):
            return self._build_from_quantitative(quantitative, wave_index, wave_progress)

        qualitative = await self._llm_reflect(
            plan, wave_index, wave_progress, blackboard, session
        )

        return self._merge_decisions(quantitative, qualitative, wave_index, wave_progress)

    async def _llm_reflect(
        self,
        plan: DagPlan,
        wave_index: int,
        wave_progress: WaveProgress,
        blackboard: TieredBlackboard,
        session: ExecutionSession | None,
    ) -> WaveReflection:
        prompt = REFLECTION_PROMPT.format(
            user_query=(session.user_query if session else "")[:500],
            complexity_level=(session.complexity_level if session else ""),
            wave_index=wave_index,
            total_waves=plan.estimated_total_waves,
            wave_summary=self._format_wave_summary(wave_progress),
            blackboard_summary=self._format_blackboard_summary(blackboard),
            plan_assumptions=self._extract_plan_assumptions(plan),
            failed_node_details=self._format_failed_nodes(plan, wave_progress),
        )

        response = await self._call_llm(prompt)
        return self._parse_reflection(response)

    def _extract_plan_assumptions(self, plan: DagPlan) -> str:
        """从 NativePlanner 的 reasoning 字段 + DagPlan 元数据中提取 Planner 原始假设.

        例如: "假设 L2 复杂度, 3 节点足够, 无 federation 需求"
        """
        assumptions = []
        if plan.complexity_level:
            assumptions.append(f"复杂度假设: {plan.complexity_level}")
        if hasattr(plan, "metadata") and plan.metadata:
            if "expected_waves" in plan.metadata:
                assumptions.append(f"预期 Wave 数: {plan.metadata['expected_waves']}")
        return "\n".join(assumptions) if assumptions else "(no explicit assumptions recorded)"
```

### 2.3 与 SupervisorLoop 集成

```python
# planner_agent.py — _supervise_node 追加 Reflection 调用
async def _supervise_node(self, state: PlannerAgentSupervisorState) -> dict[str, Any]:
    # ... Phase 11 原有 Supervisor LLM 决策逻辑 ...

    # Phase 18: Self-Reflection
    try:
        reflection = await self._reflector.reflect_after_wave(
            plan=state["dag_plan"],
            wave_index=state["current_wave_index"],
            wave_progress=self._build_wave_progress(state),
            blackboard=state.get("blackboard"),
            session=state.get("session"),
            ctx=state.get("ctx"),
        )

        # Phase 18: 反思信号写入 Blackboard.shared 层
        if state.get("blackboard"):
            state["blackboard"].put(
                f"_reflection_wave_{state['current_wave_index']}",
                reflection.model_dump(),
                tier="shared",
            )

        # Phase 18: 反思信号影响 Supervisor gate 决策
        if reflection.plan_structure_flawed and reflection.confidence >= 0.8:
            # 覆盖 Supervisor 决策 — 即使 Supervisor 说 CONTINUE, 反思说结构有问题 → ADAPT
            state["supervisor_decision"] = "ADAPT"
            state["supervisor_rationale"] += f"\n[Reflection] plan structure flawed: {reflection.suggested_adaptation[:200]}"
        elif reflection.agent_mismatch_detected and reflection.confidence >= 0.7:
            # Agent 选错 → 触发 REPLAN (让 BatchReplanner 做 S2 切换)
            state["supervisor_decision"] = "REPLAN"
    except Exception as exc:
        self._logger.warning(f"Reflection failed (non-blocking): {exc}")

    return {...}
```

### 2.4 反思信号回流 Planner（ADAPT 分支）

当 Supervisor 决定 ADAPT（整体重新规划）时，NativeLLMPlanner 需要注入反思上下文：

```python
# llm_native_planner.py — plan() 追加 reflection_context 参数
async def plan(
    self,
    user_query: str,
    *,
    available_agents: list[dict[str, Any]] | None = None,
    complexity_level: str | None = None,
    reflection_context: WaveReflection | None = None,  # Phase 18 新增
) -> PlannerOutput | None:
    # ... 原有逻辑 ...

    # Phase 18: 如果有反思上下文，追加到 prompt
    reflection_hint = ""
    if reflection_context and reflection_context.confidence >= 0.6:
        reflection_hint = REFLECTION_HINT.format(
            assumption_broken=reflection_context.assumption_description,
            agent_mismatch=reflection_context.mismatched_node_ids,
            suggestion=reflection_context.suggested_adaptation[:300],
        )

    prompt = NATIVE_PLANNER_USER_PROMPT.format(
        user_query=user_query[:1500],
        complexity=complexity_level or "L2",
        agents_raw=agents_raw,
        federation_hint=federation_hint,
        reflection_hint=reflection_hint,  # Phase 18 注入
    )
```

### 2.5 Reflection Prompt

```python
# llm_native_planner_prompts.py — 新增 REFLECTION_PROMPT + REFLECTION_HINT

REFLECTION_PROMPT = """You are a Plan Reflector for a multi-agent DAG execution loop.
Your job: after each wave completes, analyze whether the original planning assumptions
are holding, whether agents were correctly matched to tasks, and whether the overall
plan structure needs adjustment.

## Wave Summary
- Wave Index: {wave_index} / {total_waves}
- Success: {success_count}, Failed: {failed_count}, Skipped: {skipped_count}

## Planner Original Assumptions
{plan_assumptions}

## Blackboard Snapshot (key output from completed nodes)
{blackboard_summary}

## Failed Node Details
{failed_node_details}

## Decision Dimensions
1. assumption_broken: Did the Planner's original assumptions fail? (e.g., declared L2 but needed L4 federation)
2. agent_mismatch_detected: Are agents matched to wrong types of tasks? (e.g., DeepResearcher doing legal contract review)
3. bottleneck_node_ids: Which nodes are the bottleneck? (causing cascading delays or failures)
4. plan_structure_flawed: Is the overall DAG structure wrong? (e.g., too few nodes, wrong dependency order)
5. suggested_adaptation: Natural language suggestion for the next iteration

Respond with JSON only:
{{
  "assumption_broken": true/false,
  "assumption_description": "...",
  "agent_mismatch_detected": true/false,
  "mismatched_node_ids": ["n1", "n2"],
  "bottleneck_node_ids": ["n3"],
  "plan_structure_flawed": true/false,
  "suggested_adaptation": "...",
  "confidence": 0.0-1.0
}}
"""

REFLECTION_HINT = """
## Reflection from Previous Iteration (IMPORTANT — fix these issues)
⚠️ Previous assumption broken: {assumption_broken}
⚠️ Previous agent mismatches at nodes: {agent_mismatch}
💡 Suggestion: {suggestion}
"""
```

### 2.6 Settings 新开关

```python
# engine/config/settings.py — 追加 Phase 18 段

# ── Phase 18: Self-Reflection Loop ───────────────────────────────
enable_reflection_loop: bool = Field(
    default=False,
    description="Phase 18: 启用 QualitativeReflector 语义反思层（默认 False, 需 enable_supervisor_loop=True）",
)
reflection_trigger_threshold: float = Field(
    default=0.5, ge=0.0, le=1.0,
    description="Phase 18: 规则层 MetaCognition 置信度低于此阈值时触发 QualitativeReflector",
)
reflection_inject_to_adapt: bool = Field(
    default=True,
    description="Phase 18: ADAPT 分支重新规划时是否注入反思上下文",
)
reflection_inject_to_replan: bool = Field(
    default=True,
    description="Phase 18: REPLAN 分支 BatchReplanner 是否注入反思信号",
)
reflection_confidence_for_override: float = Field(
    default=0.7, ge=0.5, le=0.95,
    description="Phase 18: 反思置信度超过此阈值时可覆盖 Supervisor 原始决策",
)
```

### 2.7 新增/修改文件清单

| 文件 | 类型 | 行数增量 |
|------|------|---------|
| `domain/dynamic/services/self_reflection.py` | **新增** | ≈350 |
| `domain/entities/supervisor.py` | 追加 `WaveReflection`, `ReflectionDecision` | ≈50 |
| `domain/dynamic/services/planner_agent.py` | 追加 Reflection 调用 + Blackboard 注入 | ≈80 |
| `domain/dynamic/services/llm_native_planner.py` | 追加 `reflection_context` 参数 + REFLECTION_HINT 注入 | ≈30 |
| `domain/dynamic/services/llm_native_planner_prompts.py` | 追加 REFLECTION_PROMPT + REFLECTION_HINT | ≈45 |
| `domain/dynamic/services/batch_replanner.py` | 追加 reflection 信号消费入口 | ≈30 |
| `config/settings.py` | 追加 Phase 18 开关 | ≈25 |

### 2.8 前端适配

| 组件 | 改造 |
|------|------|
| `SupervisorPanel.vue` | 追加 Reflection Tab：展示 assumption_broken / agent_mismatch / suggested_adaptation 时间线 |
| `DynamicOrchestration.vue` | Wave 节点旁追加反思 badge（⚠️ Agent Mismatch / 🧩 Structure Flawed）|
| 新增 `ReflectionTimeline.vue` | Element Plus Timeline 展示每次反思的决策维度和置信度 |

---

## 三、Phase 19 — Plan Compiler（显式计划编译器）

### 3.1 问题诊断

当前 Phase 6 + Phase 11 的计划生成链路：

```
NativeLLMPlanner.plan() → 返回 PlannerOutput (nodes[] + causal_edges[])
  ↓
DagPlanBuilderV2 解析 → DagPlan (nodes + topological_waves)
  ↓
直接丢给 PlannerAgent SupervisorLoop 执行
```

**核心缺陷**：
1. **无结构化校验**：NativeLLMPlanner 输出 JSON 后只做 `_parse_planner_output()` 简单字段提取和 `is_valid_topology()` 粗校验。LLM 偶尔输出的 "agent_slug 不存在 / depends_on 形成死循环 / 节点间 IO type 不兼容" 要到 SupervisorLoop 执行时才报错。
2. **无计划优化**：DagPlanBuilderV2 只做 Kahn 拓扑排序生成 waves。对于"Wave 1 只有 1 个节点、Wave 2 有 5 个节点"的不均衡分布不会主动优化。
3. **无执行预估**：没有 wave 预估延迟、预估 token 消耗、预估成本——Supervisor 每轮决策靠 Supervisor LLM "感觉"，没有量化数据支撑。
4. **无 LangGraph 编译前置**：当前 PlannerAgent 在 SupervisorLoop 启动时才 StateGraph 编译（Phase 11 `planner_agent.py`），编译错误要到运行时才爆。

### 3.2 架构设计

Plan Compiler 是 NativeLLMPlanner 输出 → SupervisorLoop 执行之间的**编译中间层**：

```python
# domain/dynamic/services/plan_compiler.py — 新增 (约 450 行)

class CompiledPlan(BaseModel):
    """Phase 19: 编译后的计划 — 比 DagPlan 多 metadata + 预估指标 + 校验报告."""
    dag_plan: DagPlan
    causal_graph: CausalGraph | None = None
    validation_report: PlanValidationReport
    optimization_report: PlanOptimizationReport
    estimated_total_latency_ms: int
    estimated_total_tokens: int
    estimated_total_cost_usd: float
    compilation_warnings: list[str] = Field(default_factory=list)
    compiled_at: float

class PlanValidationReport(BaseModel):
    """四校验结果 —— 任何一项 failed=True 时 Plan Compiler 拒绝编译."""
    topology_legal: bool
    causal_order_legal: bool
    agent_capability_match: bool
    security_compliant: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

class PlanOptimizationReport(BaseModel):
    """Plan Compiler 做的三优化 —— 输出优化前后对比."""
    wave_balance_score_before: float     # 0.0 (完全不均衡) - 1.0 (完全均衡)
    wave_balance_score_after: float
    estimated_latency_before_ms: int
    estimated_latency_after_ms: int
    estimated_tokens_before: int
    estimated_tokens_after: int
    optimizations_applied: list[str] = Field(default_factory=list)

class PlanCompiler:
    """Phase 19: 显式计划编译器.

    输入: PlannerOutput (NativeLLMPlanner 输出) 或 DagPlan (Builder 输出)
    输出: CompiledPlan (校验通过 + 优化 + 预估)

    四校验:
    1. TopologyValidator — 拓扑合法 (无环、depends_on 可达性)
    2. CausalOrderValidator — 因果有序 (causal_edges 不违反 DagPlan 拓扑)
    3. AgentCapabilityValidator — 能力匹配 (每个 node 的 agent_slug 在 AgentRegistry 中存在且匹配 capability_graph)
    4. SecurityValidator — 安全合规 (无禁用的 agent_slug / execution_mode 组合)

    三优化:
    1. WaveBalancer — Wave 并行度贪心调度 (在保持拓扑序的前提下最大化 wave 并行度均衡)
    2. CostEstimator — 成本估算 (按 Agent Manifest V2 的 pricing_tier + complexity_level 估算 token 消耗)
    3. LatencyEstimator — 延迟预估 (按 Agent 历史成功率 + ExecutionMode 分类加权)
    """

    async def compile(
        self,
        planner_output: PlannerOutput | DagPlan,
        *,
        available_agents: list[dict[str, Any]] | None = None,
        manifest_map: dict[str, Any] | None = None,
        ctx: dict[str, Any] | None = None,
    ) -> CompiledPlan:
        # Step 1: 统一输入为 DagPlan
        dag_plan = self._normalize_to_dag_plan(planner_output, ctx)

        # Step 2: 四校验
        validation = await self._validate_all(dag_plan, manifest_map, available_agents)
        if not validation.topology_legal or not validation.causal_order_legal:
            raise PlanCompilationError(
                f"Plan rejected: {'; '.join(validation.errors)}",
                validation_report=validation,
            )

        # Step 3: 三优化
        optimization = await self._optimize_all(dag_plan, manifest_map)

        # Step 4: 预估
        estimated = self._estimate(dag_plan, manifest_map)

        # Step 5: 转换为 CausalGraph (如果 enable_causal_graph)
        causal_graph = None
        try:
            from agentportcore.engine.config.settings import get_settings
            if get_settings().enable_causal_graph:
                causal_graph = CausalGraph.from_dag_plan(dag_plan)
        except Exception:
            pass

        return CompiledPlan(
            dag_plan=dag_plan,
            causal_graph=causal_graph,
            validation_report=validation,
            optimization_report=optimization,
            estimated_total_latency_ms=estimated.latency_ms,
            estimated_total_tokens=estimated.tokens,
            estimated_total_cost_usd=estimated.cost_usd,
            compilation_warnings=validation.warnings + optimization.warnings,
            compiled_at=time.time(),
        )
```

### 3.3 四校验器详细设计

```python
class TopologyValidator:
    """校验: 无环 + depends_on 可达性 + 所有引用的 node_id 都存在."""

    def validate(self, dag_plan: DagPlan) -> tuple[bool, list[str], list[str]]:
        errors, warnings = [], []

        # 1. 所有 depends_on 引用的 node_id 必须存在
        existing_ids = {n.node_id for n in dag_plan.nodes}
        for node in dag_plan.nodes:
            for dep in node.depends_on:
                if dep not in existing_ids:
                    errors.append(f"node {node.node_id}: depends_on {dep} but {dep} not found")

        # 2. Kahn 拓扑排序 —— 如果无法全部排完则有环
        try:
            waves = self._topological_sort(dag_plan)
            if len(waves) < dag_plan.nodes:
                errors.append("plan contains cycle — topological sort incomplete")
        except CycleDetectedError as e:
            errors.append(f"plan contains cycle: {e}")

        # 3. 每个 node 必须有 agent_slug (Phase 6 NativePlanner 保证, Builder V2 校验)
        for node in dag_plan.nodes:
            if not node.agent_slug:
                errors.append(f"node {node.node_id}: agent_slug is empty")

        return len(errors) == 0, errors, warnings


class AgentCapabilityValidator:
    """校验: 每个 node 的 agent_slug 在 AgentRegistry 中存在 + capability_graph 匹配."""

    async def validate(
        self,
        dag_plan: DagPlan,
        manifest_map: dict[str, Any] | None,
        available_agents: list[dict[str, Any]] | None,
    ) -> tuple[bool, list[str], list[str]]:
        errors, warnings = [], []

        for node in dag_plan.nodes:
            if manifest_map and node.agent_slug not in manifest_map:
                errors.append(f"node {node.node_id}: agent_slug '{node.agent_slug}' not in AgentRegistry")
            elif available_agents:
                agent_slugs = {a.get("slug", "") for a in available_agents}
                if node.agent_slug not in agent_slugs:
                    errors.append(f"node {node.node_id}: agent_slug '{node.agent_slug}' not available")

        return len(errors) == 0, errors, warnings
```

### 3.4 三优化器详细设计

```python
class WaveBalancer:
    """在保持拓扑序的前提下最大化 Wave 并行度均衡.

    问题示例: 原计划 waves = [[A], [B, C, D, E], [F]]
    优化后  waves = [[A], [B, C], [D, E], [F]] (更均衡)
    或者   waves = [[A], [B, C, D], [E, F]] (视节点类型而定)

    策略: 对于并行 wave 中的节点, 按 "预估延迟" 近似均衡 —— 让每个 wave 的预估延迟之和相近.
    预估延迟 = f(agent 的历史平均延迟 + node 的任务复杂度)
    """

    def balance(
        self,
        dag_plan: DagPlan,
        node_latency_hints: dict[str, float],
    ) -> WaveBalancerResult:
        original_waves = dag_plan.topological_waves()
        original_score = self._compute_balance_score(original_waves, node_latency_hints)

        # 贪心重排: 对并行层做近似均衡分配
        balanced_waves = self._greedy_balance(original_waves, node_latency_hints)
        new_score = self._compute_balance_score(balanced_waves, node_latency_hints)

        return WaveBalancerResult(
            score_before=original_score,
            score_after=new_score,
            waves_before=original_waves,
            waves_after=balanced_waves,
            optimized=new_score > original_score + 0.1,
        )


class CostEstimator:
    """按 Agent 历史 token 消耗 + manifest_v2 pricing_tier 估算 Plan 总 Token 和成本."""

    async def estimate(
        self,
        dag_plan: DagPlan,
        manifest_map: dict[str, Any] | None,
        session: ExecutionSession | None = None,
    ) -> CostEstimate:
        total_tokens = 0
        total_cost = 0.0

        for node in dag_plan.nodes:
            # 基础: 根据 complexity_level 估算每个节点的 token
            base_per_node = self._base_tokens_by_complexity(
                session.complexity_level if session else "L2"
            )

            # 加上 Agent 历史偏移
            if manifest_map and node.agent_slug in manifest_map:
                manifest = manifest_map[node.agent_slug]
                base_per_node *= getattr(manifest, "token_multiplier", 1.0)
                pricing = getattr(manifest, "pricing_tier", "pro")
                per_1k = {"free": 0.0005, "pro": 0.002, "enterprise": 0.005}.get(pricing, 0.002)
                total_cost += (base_per_node / 1000) * per_1k

            total_tokens += int(base_per_node)

        return CostEstimate(tokens=total_tokens, cost_usd=round(total_cost, 4))
```

### 3.5 与 SupervisorLoop 集成

```python
# planner_agent.py — state_node 改造: Plan Compiler 作为前置

async def _state_node(self, state: PlannerAgentSupervisorState) -> dict[str, Any]:
    # ... Phase 11 原有状态初始化 ...

    # Phase 19: 首次规划或 ADAPT 重规划时, 走 Plan Compiler 链路
    compiled = state.get("compiled_plan")
    if compiled is None or state.get("supervisor_decision") == "ADAPT":
        planner_output = await self._native_planner.plan(
            user_query=state["user_query"],
            complexity_level=state.get("complexity_level"),
            available_agents=state.get("available_agents"),
            reflection_context=state.get("reflection_context"),  # Phase 18 注入
        )

        if planner_output is None:
            return {"supervisor_decision": "ABORT", "supervisor_rationale": "NativePlanner failed"}

        try:
            compiled = await self._plan_compiler.compile(
                planner_output,
                manifest_map=state.get("manifest_map"),
                available_agents=state.get("available_agents"),
                ctx=state.get("ctx"),
            )
        except PlanCompilationError as e:
            # 校验失败 → 降级: 绕过 Plan Compiler, 直接用 DagPlan (Phase 6 兼容)
            self._logger.warning(f"PlanCompiler rejected plan, falling back: {e}")
            compiled = CompiledPlan(
                dag_plan=DagPlan.from_planner_output(planner_output),
                validation_report=e.validation_report,
                optimization_report=PlanOptimizationReport(),
                estimated_total_latency_ms=0,
                estimated_total_tokens=0,
                estimated_total_cost_usd=0.0,
                compilation_warnings=["PlanCompiler bypassed"],
                compiled_at=time.time(),
            )

    return {
        "dag_plan": compiled.dag_plan,
        "compiled_plan": compiled,  # Phase 19 新增 State 字段
        # ... 其他字段 ...
    }
```

### 3.6 Settings 新开关

```python
# ── Phase 19: Plan Compiler ─────────────────────────────────────
enable_plan_compiler: bool = Field(
    default=False,
    description="Phase 19: 启用 Plan Compiler 四校验 + 三优化（默认 False, 直接用 DagPlan 兼容）",
)
plan_compiler_strict_mode: bool = Field(
    default=False,
    description="Phase 19: strict=True 时校验失败抛异常终止; strict=False 时降级绕过",
)
plan_compiler_enable_wave_balancing: bool = Field(
    default=False,
    description="Phase 19: 三优化中是否启用 WaveBalancer (建议与 enable_plan_compiler 同时开启)",
)
plan_compiler_enable_cost_estimation: bool = Field(
    default=False,
    description="Phase 19: 三优化中是否启用 CostEstimator (需要 Agent Manifest V2)",
)
plan_compiler_validation_max_llm_agents: int = Field(
    default=5, ge=1, le=20,
    description="Phase 19: AgentCapabilityValidator 最多同时校验的 agent 数量 (防 LLM 超限)",
)
```

### 3.7 新增/修改文件清单

| 文件 | 类型 | 行数增量 |
|------|------|---------|
| `domain/dynamic/services/plan_compiler.py` | **新增** | ≈450 |
| `domain/entities/supervisor.py` | 追加 `CompiledPlan`, `PlanValidationReport`, `PlanOptimizationReport`, `PlanCompilationError` | ≈80 |
| `domain/dynamic/services/planner_agent.py` | 追加 Plan Compiler 调用 + compiled_plan State 字段 | ≈60 |
| `config/settings.py` | 追加 Phase 19 开关 | ≈25 |

### 3.8 前端适配

| 组件 | 改造 |
|------|------|
| 新增 `PlanCompilerReport.vue` | 四校验结果 Badge + 三优化前后对比（Wave 数量/延迟/Token）|
| `DynamicOrchestration.vue` | 追加 Compiled 标签页，展示预估延迟/token/cost |

---

## 四、Phase 20 — Agent Manifest V2（结构化能力契约）

### 4.1 问题诊断

当前 Agent 能力描述链路：

```python
# BaseAgent 的能力来源:
# 1. AgentRegistry.register() 时的 description 文本 (自由文本)
# 2. AgentInstance 的 description (实例层配置，同样自由文本)
# 3. capability_graph.py 的语义相似度匹配 (Embedding 比较)
```

**核心缺陷**：
1. **自由文本不可机器精确消费**：Replanner S2 做 Agent 切换时靠关键词匹配 + 语义相似度，会出现 "LegalReviewerAgent 有 description='法务合同审核能力'" 但不知道它是否**真的接受 `ContractDocument` 类型输入 / 输出 `LegalReviewResult` 类型结果**。
2. **ExecutionMode 能力声明不结构化**：FederationRouter 不知道某个 Agent 是否支持 `FEDERATED` / `ISOLATED` / `CONDITIONAL` 模式——Phase 14 FederationCircuit 熔断时只能看 agent_slug 能不能切，不能精确判断"切过去会不会因为模式不兼容而失败"。
3. **Fallback 策略缺乏契约**：当 `NativeLLMPlanner.plan()` 生成 `agent_slug="X"` 但 X 不在 AgentRegistry 时，DagPlanBuilderV2 的 fallback 是随便找一个能力相似的 Agent——没有 Agent 的"输入输出 Schema 兼容性校验"。

### 4.2 架构设计：AgentManifestV2

AgentManifestV2 是 Agent 的**结构化能力契约**，在 Agent 注册时自动生成或手动声明，向下兼容自由文本 description。

```python
# domain/entities/agent_manifest.py — 新增 (约 280 行)

class CapabilitySpec(BaseModel):
    """单个能力声明 —— 支持 tags 分层 + 可选输入输出类型约束."""
    slug: str                                    # "legal_contract_review"
    category: str                                # "legal" / "research" / "risk" / "code"
    description: str                            # 自由文本描述 (保持兼容)
    input_types: list[str] = Field(default_factory=list)   # ["ContractDocument", "Document"]
    output_types: list[str] = Field(default_factory=list)  # ["LegalReviewResult"]
    confidence_score: float = Field(default=0.0)   # Agent 声明该能力的置信度

class AgentInputSchema(BaseModel):
    """Agent 的结构化输入 Schema —— Pydantic / JSONSchema 兼容."""
    type: Literal["pydantic", "json_schema"] = "pydantic"
    schema: dict[str, Any] | str = ""             # 完整 Schema 定义
    examples: list[dict[str, Any]] = Field(default_factory=list)

class AgentOutputSchema(BaseModel):
    """Agent 的结构化输出 Schema."""
    type: Literal["pydantic", "json_schema"] = "pydantic"
    schema: dict[str, Any] | str = ""
    examples: list[dict[str, Any]] = Field(default_factory=list)

class PricingTier(str, Enum):
    FREE = "free"           # 本地 Ollama 等
    PRO = "pro"             # 标准商用模型
    ENTERPRISE = "enterprise"  # 私有化部署

class AgentManifestV2(BaseModel):
    """Phase 20: Agent 结构化能力契约 —— BaseAgent 级别的类型声明."""

    slug: str
    version: str = "1.0.0"

    # ── 能力声明 ──
    capabilities: list[CapabilitySpec] = Field(default_factory=list)

    # ── 输入输出 Schema ──
    input_schema: AgentInputSchema | None = None
    output_schema: AgentOutputSchema | None = None

    # ── 执行能力声明 ──
    supported_execution_modes: list[ExecutionMode] = Field(default_factory=list)
    max_subagent_depth: int = Field(default=1, ge=0, le=5)
    federation_ready: bool = False
    max_expected_latency_ms: int = Field(default=30000)  # Agent 自声明的最大预期延迟
    token_multiplier: float = Field(default=1.0)         # 消耗 token 倍数 (相对 L2 基准)

    # ── 生产能力 ──
    pricing_tier: PricingTier = PricingTier.PRO
    rate_limit_per_minute: int = Field(default=60)
    supports_streaming: bool = True
    supports_multimodal: bool = False

    # ── 元数据 ──
    description: str = ""                      # 原始自由文本描述 (兼容 Phase 1-19)
    examples: list[dict[str, Any]] = Field(default_factory=list)  # Few-shot 规划示例
    tags: list[str] = Field(default_factory=list)

    # ── 向后兼容 ──
    def fallback_to_v1(self) -> dict[str, Any]:
        """Phase 1-19 代码还在用 manifest_map.get(agent_slug).get('description') ——
        这个方法让 V2 能被 V1 代码透明消费."""
        return {
            "slug": self.slug,
            "description": self.description or self._auto_generate_description(),
            "capabilities": [c.slug for c in self.capabilities],
            # ... V1 需要的其他字段 ...
        }

    def _auto_generate_description(self) -> str:
        """从 capabilities 自动生成 V1 格式的 description."""
        if self.capabilities:
            caps = ", ".join(c.slug for c in self.capabilities[:3])
            return f"Agent capable of: {caps}"
        return self.slug
```

### 4.3 BaseAgent 集成

```python
# agents/base.py — BaseAgent 追加 manifest_v2 属性

class BaseAgent:
    manifest_v2: AgentManifestV2 | None = None

    def __init_subclass__(cls, **kwargs):
        # 自动从类属性推断 AgentManifestV2
        super().__init_subclass__(**kwargs)
        cls.manifest_v2 = cls._infer_manifest_v2()

    @classmethod
    def _infer_manifest_v2(cls) -> AgentManifestV2:
        """从 cls 的类注解 + description + execution_modes 自动推导 Manifest V2.

        如果子类显式定义了 manifest_v2 属性, 则用显式值.
        否则从已有的 cls.agent_slug / cls.description / cls.execution_modes 等推导.
        """
        # 推导逻辑:
        # - capabilities: 从 description 关键词 + execution_modes 推导
        # - pricing_tier: 从 LLM Provider 配置推导
        # - federation_ready: 从是否继承 FederationAgentBase 推导
        ...
```

### 4.4 AgentRegistry 升级

```python
# agents/registry.py — AgentRegistry 升级

class AgentRegistry(AgentRegistryPort):
    async def get_manifest_v2(self, agent_slug: str) -> AgentManifestV2 | None:
        """Phase 20: 获取 AgentManifestV2 —— 如果没有 V2, 自动从 V1 生成."""
        agent_cls = self._agents.get(agent_slug)
        if agent_cls is None:
            return None

        if hasattr(agent_cls, "manifest_v2") and agent_cls.manifest_v2 is not None:
            return agent_cls.manifest_v2

        # 从 V1 自动推导 V2
        return self._derive_manifest_v2_from_v1(agent_cls)

    def _derive_manifest_v2_from_v1(self, agent_cls: type[BaseAgent]) -> AgentManifestV2:
        """Phase 1-19 注册的 Agent 自动升级到 Manifest V2."""
        description = getattr(agent_cls, "description", "") or agent_cls.agent_slug
        execution_modes = getattr(agent_cls, "execution_modes", ["isolated"])

        capabilities = self._extract_capabilities_from_description(description)

        return AgentManifestV2(
            slug=agent_cls.agent_slug,
            description=description,
            capabilities=capabilities,
            supported_execution_modes=[ExecutionMode(m) for m in execution_modes],
            # ... 其他默认值 ...
        )
```

### 4.5 Phase 4 CapabilityGraph 自动升级

```python
# domain/dynamic/services/capability_graph.py — 追加 Manifest V2 消费入口

class CapabilityGraph:
    async def register_from_manifest_v2(self, manifest: AgentManifestV2) -> None:
        """Phase 20: 从 Manifest V2 自动抽取 capability 节点 + 边.

        替换 Phase 4 的 Embedding-only 方式 —— 结构化能力优先, 语义相似度回退.
        """
        for cap in manifest.capabilities:
            self.add_node(
                node_id=f"{manifest.slug}:{cap.slug}",
                agent_slug=manifest.slug,
                capability_slug=cap.slug,
                category=cap.category,
                confidence=cap.confidence_score,
            )

        # 能力间隐含关系: "legal_contract_review" → 属于 "legal" category
        # 可用于 Replanner S2 的结构化匹配
        ...
```

### 4.6 Settings 新开关

```python
# ── Phase 20: Agent Manifest V2 ────────────────────────────────
enable_agent_manifest_v2: bool = Field(
    default=False,
    description="Phase 20: 启用 AgentManifestV2 结构化能力契约（默认 False, 保持 V1 description 模式兼容）",
)
manifest_v2_auto_derive_from_v1: bool = Field(
    default=True,
    description="Phase 20: 未显式声明 V2 的 Agent 是否从 V1 自动推导",
)
manifest_v2_enforce_in_plan_compiler: bool = Field(
    default=False,
    description="Phase 20: PlanCompiler AgentCapabilityValidator 是否强制用 V2 校验 (否则 V2/V1 双路)",
)
```

### 4.7 新增/修改文件清单

| 文件 | 类型 | 行数增量 |
|------|------|---------|
| `domain/entities/agent_manifest.py` | **新增** | ≈280 |
| `agents/base.py` | 追加 `manifest_v2` 属性 + 自动推导逻辑 | ≈60 |
| `agents/registry.py` | 追加 `get_manifest_v2()` + V1→V2 推导 | ≈50 |
| `domain/dynamic/services/capability_graph.py` | 追加 `register_from_manifest_v2()` | ≈40 |
| `domain/dynamic/services/plan_compiler.py` | AgentCapabilityValidator 支持 V2 | ≈30 |
| `domain/dynamic/services/replanner.py` | S2 策略支持 V2 结构化匹配 | ≈40 |
| `config/settings.py` | 追加 Phase 20 开关 | ≈15 |

### 4.8 前端适配

| 组件 | 改造 |
|------|------|
| `Agents.vue` | 追加 Manifest V2 Tab：结构化能力树 + 输入输出 Schema + ExecutionMode 支持列表 |
| `AgentInstances.vue` | 实例详情追加 Manifest V2 只读展示 |

---

## 五、Phase 21 — Capability-Aware Replanner + Direct Handoff

### 5.1 问题诊断

Phase 3 Replanner S2 策略（切换 Agent）当前链路：
```
失败节点 X (agent_slug="DeepResearcher")
  → Replanner._switch_agent()
  → Phase 4 capability_graph.find_semantic_similar(description, top_k=3)
  → 语义相似度回退到"关键词包含 'legal'" → 选到 "LegalReviewerAgent"
```

**缺陷**：
1. **无结构化能力匹配**：不知道 "LegalReviewerAgent" 是否**真的**支持 ISOLATED 模式（如果原来的 X 是 ISOLATED）
2. **无历史成功率加权**：两个候选 Agent 语义相似度相同但一个历史成功率 90%、另一个 40%——当前策略不会优先选 90% 的
3. **Agent 间只能通过 DAG 顺序调度**：Agent 运行时遇到计划外情况（"这个问题我处理不了，应该给 RiskAssessorAgent"），必须等 Supervisor 判定 → BatchReplanner 介入 → 重新规划 DAG → 下一 wave 才能切换，延迟高

### 5.2 架构设计 A：Capability-Aware Replanner

```python
# domain/dynamic/services/replanner.py — S2 策略升级

class Replanner:
    async def _switch_agent(self, failed_node: DagNode, ctx: ReplannerContext) -> DagPlanPatch:
        """Phase 21: 结构化能力匹配 + 历史成功率加权 + Manifest V2 校验."""

        # Step 1: 从 Manifest V2 提取失败节点的能力需求
        required_caps = await self._extract_required_capabilities(failed_node)
        execution_mode = failed_node.execution_mode

        # Step 2: 从 CapabilityGraph 找同能力/超集能力的 agent
        candidates = await self._capability_graph.find_candidates(
            required_capabilities=required_caps,
            execution_mode=execution_mode,          # Phase 21 新增: 模式兼容校验
            exclude_slug=failed_node.agent_slug,
            max_results=5,
        )

        # Step 3: Manifest V2 结构化校验 (如果 manifest_v2 可用)
        validated = []
        for c in candidates:
            manifest = await self._registry.get_manifest_v2(c.agent_slug)
            if manifest and not self._is_execution_mode_supported(manifest, execution_mode):
                continue
            validated.append(c)

        # Step 4: 历史成功率 + 延迟加权排序
        scored = await self._score_by_history(validated, ctx.session.complexity_level)
        best = scored[0] if scored else None

        if best is None:
            return self._fallback_to_s3_skip(failed_node)

        # Step 5: 生成 Patch
        return DagPlanPatch(
            modified_nodes={
                failed_node.node_id: DagNodePatch(
                    agent_slug=best.agent_slug,
                    patch_reason=f"S2 switch: {failed_node.agent_slug} → {best.agent_slug} "
                                 f"(capability-aware, score={best.score:.2f})",
                )
            },
        )
```

### 5.3 架构设计 B：Direct Handoff

Agent 运行时遇到计划外情况时，**绕过 Planner 规划**直接 Handoff 给目标 Agent。

```python
# agents/base.py — BaseAgent 追加 dynamic_handoff

class BaseAgent:
    async def dynamic_handoff(
        self,
        target_slug: str,
        context: dict[str, Any],
        *,
        reason: str = "",
        ctx: dict[str, Any] | None = None,
    ) -> HandoffResult:
        """Phase 21: 运行时直接 Handoff —— 绕过 Planner 规划链路.

        使用场景: Agent 在执行中遇到计划外情况, 不需要等 SupervisorLoop 判定
        + BatchReplanner 介入 + 重新规划 DAG —— 直接路由给目标 Agent.

        与现有 build_handoff_tools (Agent 内部 Tool 调用) 的区别:
        - build_handoff_tools: Agent A 的 LLM 调用 Agent B 的 Tool → Agent B 作为 Tool 执行
        - dynamic_handoff: Agent A 主动放弃当前任务 → 整个执行流切到 Agent B → 目标 Agent 执行完后返回结果给 Blackboard

        实现逻辑:
        1. 校验 target_slug 在 AgentRegistry 中存在
        2. 创建一个临时 DagNode (node_id="_handoff_{uuid}", agent_slug=target_slug)
        3. 将 context 序列化到 DagNode.task_description
        4. 标记当前节点为 Handoff 触发 (handoff_triggered=True)
        5. SupervisorLoop 检测到 handoff_triggered 后 → 将这个临时节点作为下一个 wave 执行
        6. 执行完后把结果写 Blackboard.shared
        """
        ...


# agents/middlewares/core.py — 新增 DynamicHandoffMiddleware

class DynamicHandoffMiddleware(AgentMiddleware):
    """Phase 21: 拦截 Agent 输出, 检测 Handoff 意图, 路由给目标 Agent."""

    async def intercept_output(self, agent_id: str, output: Any, ctx: dict[str, Any]) -> HandoffResult | None:
        # 检测 LLM 输出中的 handoff 意图:
        # - 结构化: output 包含 {"handoff_to": "agent_slug", "reason": "..."}
        # - 半结构化: output 文本中包含 "handoff to X" / "交给 X 处理" 等关键词
        ...
```

### 5.4 与 SupervisorLoop 集成

```python
# planner_agent.py — exec_node 追加 Direct Handoff 检测

async def _exec_node(self, state: PlannerAgentSupervisorState) -> dict[str, Any]:
    # ... Phase 11 原有执行逻辑 ...

    # Phase 21: 检查是否有 dynamic_handoff 信号
    if self._has_pending_direct_handoff(state):
        handoff = self._consume_pending_handoff(state)
        # 生成临时 DagNode 插入下一个 wave
        temp_node = self._make_handoff_node(handoff)
        state["dag_plan"].nodes.append(temp_node)
        # 临时节点完成后直接进入 supervise (不 replan)
        ...
```

### 5.5 Settings 新开关

```python
# ── Phase 21: Capability-Aware Replanner + Direct Handoff ────────
enable_capability_aware_replanner: bool = Field(
    default=False,
    description="Phase 21: Replanner S2 策略启用 Manifest V2 结构化能力匹配",
)
enable_direct_handoff: bool = Field(
    default=False,
    description="Phase 21: Agent 运行时绕过 Planner 直接 Handoff",
)
direct_handoff_max_depth: int = Field(
    default=2, ge=1, le=5,
    description="Phase 21: 单次 Run 中 Direct Handoff 最大允许嵌套深度 (防止失控)",
)
direct_handoff_auto_route: bool = Field(
    default=False,
    description="Phase 21: Agent 输出模糊意图时是否自动路由到 MetaAgentRouterV2 匹配",
)
replanner_s2_score_history_weight: float = Field(
    default=0.4, ge=0.0, le=1.0,
    description="Phase 21: S2 候选 Agent 排序中, 历史成功率权重 (剩余为 Manifest V2 能力匹配分)",
)
```

### 5.6 新增/修改文件清单

| 文件 | 类型 | 行数增量 |
|------|------|---------|
| `domain/dynamic/services/replanner.py` | S2 策略结构化重构 | ≈200 重构 |
| `agents/base.py` | 追加 `dynamic_handoff()` + `HandoffResult` | ≈100 |
| `agents/middlewares/core.py` | 追加 `DynamicHandoffMiddleware` | ≈60 |
| `domain/entities/agent.py` | 追加 `HandoffRequest`, `HandoffResult`, `CapabilityMatchResult` | ≈40 |
| `domain/dynamic/services/planner_agent.py` | exec_node 追加 Direct Handoff 检测 | ≈40 |
| `config/settings.py` | 追加 Phase 21 开关 | ≈20 |

---

## 六、Phase 22 — Plan Tree（递归子计划嵌套）

### 6.1 问题诊断

当前 SubAgent 嵌套链路（Phase 1-17 已实现）：
```python
# planner_agent.py / SubAgentExecutor
sub_agent = AgentRegistry.get("DeepResearcherSubAgent")
result = await sub_agent.run(
    query="深入调研 AI Agent 平台",
    ctx={"parent_run_id": run_id},
)
# SubAgent 内部自己跑了一个 DagPlan (但这个 DagPlan 不纳入父 Plan 视图)
# 只返回最终 output, 中间过程 (Wave 进度/失败/重规划) 不持久化、不回放、不被 DeltaCheckpoint 覆盖
```

**核心缺陷**：
1. **嵌套子计划不可见**：父 Plan 只看到一个 ISOLATED DagNode 的 input/output，看不到 SubAgent 内部的 Wave 进度、CausalGraph 循环、BatchReplanner 改动。调试时要追到 `parent_run_id` 手动找子 Run。
2. **DeltaCheckpoint 不覆盖嵌套**：父 Run 的 DeltaCheckpoint 不包含子 Plan 的节点状态变化——父 Run 恢复时子 Run 不会自动恢复，除非手动查 `parent_run_id` 关联。
3. **PlanMemory 不吸收嵌套经验**：父 Plan 的执行经验（"node n2 失败，因为让 DeepResearcher 做了法务审核"）和子 Plan 的执行经验（"子 Plan 的 n3 Researcher 超时了"）不会一起存入 PlanMemory，导致 Plan Memory 学习碎片化。

### 6.2 架构设计：PlanTree

```python
# domain/entities/plan_tree.py — 新增 (约 300 行)

class PlanTreeNode(BaseModel):
    """PlanTree 的节点 —— 可以是 DagNode，也可以是嵌套的子 Plan."""
    node_id: str
    node_type: Literal["dag_node", "sub_plan"]
    dag_node: DagNode | None = None
    sub_plan_id: str | None = None        # 指向子 PlanTree 的根节点
    parent_plan_id: str | None = None
    children: list[str] = Field(default_factory=list)
    # Phase 17 DeltaCheckpoint 兼容: 每个节点有独立 checkpoint timeline
    checkpoint_timeline: list[RunDelta] = Field(default_factory=list)

class PlanTree(BaseModel):
    """Phase 22: 递归子计划树 —— 统一父子 Plan 的执行/持久化/回放.

    类比 LangGraph Subgraph: 父 StateGraph 包含一个子 StateGraph, 编译时合并.
    但 PlanTree 不做编译时合并, 而是做运行时树状调度:
    - 父 Plan 的某个 DagNode (execution_mode=ISOLATED) 触发 SubAgent → 创建子 PlanTree
    - 子 PlanTree 作为 PlanTree.children 挂载到父 PlanTree 上
    - 父 PlanTree 统一驱动 SupervisorLoop (递归调用, max_depth 保护)
    - DeltaCheckpoint 统一存储 (父子 Plan 的 delta 一起存, run_id + sub_plan_path 区分)
    """
    tree_id: str
    root_plan: DagPlan                    # 根 DagPlan
    root_causal_graph: CausalGraph | None = None
    nodes: dict[str, PlanTreeNode] = Field(default_factory=dict)
    depth: int = 0                        # 当前树深度
    max_depth: int = 3                    # Phase 20 Manifest V2 子嵌套声明
    leaf_plan_ids: list[str] = Field(default_factory=list)   # 所有叶子 Plan 的 ID

    def add_sub_plan(self, parent_node_id: str, sub_plan_tree: "PlanTree") -> str:
        """将子 Plan 挂载到父节点, 返回 sub_plan_id."""
        ...

    def flatten_for_execution(self) -> DagPlan:
        """将 PlanTree 展开为扁平 DagPlan —— 供 Phase 19 Plan Compiler 编译."""
        # 策略: 子 Plan 的所有节点重新编号为 "{parent_node_id}_orig_node_id"
        # depends_on 引用保留
        # ExecutionMode: 如果子 Plan 根节点 ISOLATED → 子 Plan 整体 ISOLATED
        ...

    def replay(self, run_id: str) -> SupervisorState:
        """统一回放: 父 Plan delta + 所有子 Plan delta 合并回放."""
        ...

    def collect_experience(self) -> list[PlanExperience]:
        """Phase 5 PlanMemory 经验收集: 父子 Plan 的执行经验一起收集."""
        ...
```

### 6.3 与 SupervisorLoop 集成

```python
# planner_agent.py — exec_node 追加 PlanTree 子计划创建

async def _exec_node(self, state: PlannerAgentSupervisorState) -> dict[str, Any]:
    # ... Phase 11 原有执行逻辑 ...

    # Phase 22: 如果当前 DagNode 是 ISOLATED + 声明了 sub_agent, 创建子 PlanTree
    for node in wave_nodes:
        if (node.execution_mode == ExecutionMode.ISOLATED
            and getattr(node, "sub_agent_slug", None)
            and get_settings().enable_plan_tree):

            sub_agent = AgentRegistry.get(node.sub_agent_slug)
            sub_plan = await self._build_sub_plan(
                sub_agent, node.task_description, state
            )
            # 挂载到 PlanTree
            if state.get("plan_tree"):
                state["plan_tree"].add_sub_plan(node.node_id, sub_plan)
            # 子 Plan 递归执行 (复用 PlannerAgent, 但 depth+1)
            sub_result = await self._run_sub_plan_recursive(sub_plan, depth=state.get("depth", 0) + 1)
            # 子 Plan 结果写入父 Blackboard
            ...
```

### 6.4 Settings 新开关

```python
# ── Phase 22: Plan Tree ────────────────────────────────────────
enable_plan_tree: bool = Field(
    default=False,
    description="Phase 22: 启用 PlanTree 递归子计划嵌套（默认 False, 保持 Phase 1-17 SubAgent 扁平模式兼容）",
)
plan_tree_max_depth: int = Field(
    default=3, ge=1, le=6,
    description="Phase 22: PlanTree 最大嵌套深度 (防递归失控)",
)
plan_tree_delta_unified_checkpoint: bool = Field(
    default=True,
    description="Phase 22: 是否统一父子 Plan 的 DeltaCheckpoint (Phase 17 深化)",
)
plan_tree_memory_unified_collection: bool = Field(
    default=True,
    description="Phase 22: 是否统一父子 Plan 的 PlanMemory 经验收集 (Phase 5 深化)",
)
```

### 6.5 新增/修改文件清单

| 文件 | 类型 | 行数增量 |
|------|------|---------|
| `domain/entities/plan_tree.py` | **新增** | ≈300 |
| `domain/dynamic/services/planner_agent.py` | exec_node 追加 PlanTree 子计划创建 + 递归执行 | ≈120 |
| `infrastructure/checkpoint/delta_store.py` | 追加 sub_plan_path 字段 + 统一回放 | ≈80 |
| `domain/dynamic/services/plan_memory.py` | 追加 collect_from_plan_tree() | ≈40 |
| `config/settings.py` | 追加 Phase 22 开关 | ≈15 |

### 6.6 前端适配

| 组件 | 改造 |
|------|------|
| `DynamicOrchestration.vue` | 追加树形视图 Tab：父子 Plan 层级展开/折叠 |
| `CheckpointReplayPanel.vue` | 追加 PlanTree 统一回放：选择 run_id 后自动展开所有子 Plan 节点 |
| `TieredBlackboardPanel.vue` | 追加 sub_plan_path 筛选器 |

---

## 七、Phase 23 — 生产级加固（Fault Injection + Cost-Aware + Replay Regression Test）

### 7.1 Fault Injection + Chaos Engineering

```python
# domain/dynamic/services/dag_chaos_runner.py — 新增 (约 280 行)

class FaultScenario(BaseModel):
    fault_type: Literal["timeout", "agent_unavailable", "intermittent", "dependency_corruption", "blackboard_staleness"]
    target_node_id: str
    # 场景参数
    delay_ms: int = 0
    fail_rate: float = 0.0
    injected_at_iteration: int = 0   # 第几次 Supervisor 循环时注入

class DagChaosRunner:
    """Phase 23: 故障注入测试 —— 用于 Phase 11-22 所有新功能的端到端验收.

    用法: 在 CI/CD 中自动跑, 也可以本地手动指定故障场景回放.
    输出: DagChaosReport —— 哪些策略在什么故障下触发了, 成功率多少, 恢复时间多少.
    """

    async def run(
        self,
        dag_plan: DagPlan | CompiledPlan,
        fault_scenarios: list[FaultScenario],
        *,
        enable_all_new_phases: bool = True,  # 打开 P18-P22 所有开关
    ) -> DagChaosReport:
        # 在 DagExecutorV2 中注入 fault interceptor
        # Phase 14 FederationCircuit 测试: 注入 agent_unavailable → 看 Circuit 是否 OPEN → HALF_OPEN → CLOSED
        # Phase 12 BatchReplanner 测试: 注入多个节点 fail_rate → 看 BatchReplanner 并发 S1-S4 触发
        # Phase 18 Self-Reflection 测试: 注入 agent_mismatch → 看 Reflection 是否检测到并触发 ADAPT
        ...
```

### 7.2 Cost-Aware Wave 预算分配

```python
# domain/dynamic/services/cost_budget_allocator.py — 新增 (约 200 行)

class WaveBudget(BaseModel):
    wave_index: int
    budget_tokens: int
    budget_cost_usd: float
    allocated_per_node: dict[str, int]  # node_id → 分配 token
    actual_cost_usd: float = 0.0

class CostBudgetAllocator:
    """Phase 23: 按 Wave 预算分配 —— Supervisor 每轮决策时做动态预算.

    与 Phase 19 Plan Compiler CostEstimator 的区别:
    - Plan Compiler 在编译阶段做"预估值"
    - CostBudgetAllocator 在执行阶段做"动态分配" —— 实际 token 消耗偏离预估时自动调整

    与 TokenGovernor (Phase 5) 的关系:
    - TokenGovernor 是总量硬限制 (run 级别 max_tokens)
    - CostBudgetAllocator 是 wave 级动态预算 (细分到每个 wave / 每个节点)
    """

    async def allocate(
        self,
        compiled_plan: CompiledPlan,
        iteration: int,
        waves_left: int,
        remaining_budget_tokens: int,
        session: ExecutionSession | None = None,
    ) -> list[WaveBudget]:
        # 贪心分配: 给剩余 wave 按预估比例分配, 前几 wave 略宽松, 后几 wave 保守
        ...

    def check_overrun(self, node_id: str, actual_tokens: int, wave_budget: WaveBudget) -> bool:
        """节点实际消耗超过分配 → 返回 True → 触发降级 (用 cheaper model / skip node)."""
        return actual_tokens > wave_budget.allocated_per_node.get(node_id, 0) * 1.2
```

### 7.3 Plan Replay + Regression Testing

```python
# domain/dynamic/services/plan_regression_test.py — 新增 (约 250 行)

class PlanRegressionTest:
    """Phase 23: 计划回放对比 —— 用 DeltaCheckpoint 回放 baseline Run, 对比新 Planner 产出.

    核心思路:
    1. 选一个生产上的黄金 Run (run_id=X) 作为 baseline
    2. 用新的 NativeLLMPlanner / PlanCompiler 对同一个 user_query 重新规划 → 新 DagPlan
    3. 用相同的 execution history 驱动 DeltaCheckpoint 回放 → 新 Run 的结果
    4. 自动对比 PlanDiff: 节点数变化 / replan 次数 / token 消耗 / 最终 output 语义相似度
    """

    async def compare(
        self,
        baseline_run_id: str,
        new_planner_config: dict[str, Any] | None = None,
    ) -> PlanRegressionReport:
        # Step 1: 从 DeltaCheckpointStore 拉 baseline Run 的初始 Plan + 所有 delta
        # Step 2: 从 baseline Plan 提取 user_query, complexity_level
        # Step 3: 用 NativeLLMPlanner + PlanCompiler 重新规划 → new CompiledPlan
        # Step 4: 回放 baseline Run 的所有 delta (模拟相同的执行环境) → new Run state
        # Step 5: 对比: 节点数 / replan 次数 / token / 最终 output
        ...

class PlanDiff(BaseModel):
    node_count_before: int
    node_count_after: int
    node_ids_added: list[str]
    node_ids_removed: list[str]
    node_agent_changed: dict[str, tuple[str, str]]  # node_id → (old_agent, new_agent)
    wave_structure_changed: bool
    total_replan_count_diff: int
    total_tokens_diff: int
    final_output_similarity: float  # 0.0-1.0 (语义相似度)
    is_regression: bool = False       # similarity < 0.7 → 标记为回退
```

### 7.4 Settings 新开关

```python
# ── Phase 23: 生产级加固 ────────────────────────────────────────
enable_cost_budget_allocator: bool = Field(
    default=False,
    description="Phase 23: 启用 Wave 级动态预算分配（默认 False, TokenGovernor 总量硬限制保留）",
)
cost_budget_per_wave_ratio: float = Field(
    default=0.25, ge=0.05, le=0.5,
    description="Phase 23: 单 Wave 预算占总预算的比例上限",
)
chaos_runner_enabled_in_ci: bool = Field(
    default=False,
    description="Phase 23: CI/CD 是否自动运行 DagChaosRunner 测试",
)
plan_regression_test_enabled: bool = Field(
    default=False,
    description="Phase 23: 生产部署前是否自动运行 PlanRegressionTest",
)
plan_regression_similarity_threshold: float = Field(
    default=0.7, ge=0.5, le=0.95,
    description="Phase 23: 最终 output 语义相似度低于此阈值时标记为回退",
)
```

### 7.5 新增/修改文件清单

| 文件 | 类型 | 行数增量 |
|------|------|---------|
| `domain/dynamic/services/dag_chaos_runner.py` | **新增** | ≈280 |
| `domain/dynamic/services/cost_budget_allocator.py` | **新增** | ≈200 |
| `domain/dynamic/services/plan_regression_test.py` | **新增** | ≈250 |
| `domain/entities/plan.py` | 追加 `FaultScenario`, `PlanRegressionReport`, `WaveBudget`, `PlanDiff` | ≈80 |
| `domain/dynamic/services/planner_agent.py` | 追加 CostBudgetAllocator 集成 | ≈40 |
| `config/settings.py` | 追加 Phase 23 开关 | ≈25 |

---

## 八、Phase 24 — 可观测性与协议对齐（Visualization + Benchmark + A2A/MCP/AG-UI）

### 8.1 Plan Visualization — Diff & Timeline & Live Blackboard Inspector

前端已有 `CausalGraphCanvas.vue`、`SupervisorPanel.vue`、`DynamicOrchestration.vue`、`TieredBlackboardPanel.vue`、`CheckpointReplayPanel.vue`。Phase 24 新增三个能力：

```typescript
// 前端 engine-ui-kit 追加

// 1. PlanDiffViewer.vue —— 可视化两个 Plan 的差异
// 对比 baseline vs new: 节点增删标绿色/红色, agent 切换标黄色
// 用于 Phase 23 PlanRegressionTest 结果展示

// 2. TimelineView.vue —— 时间线视图
// 横向时间轴, 每个 Wave 是一个段
// 段内: 节点执行时间条 + token 消耗 (柱状) + replan 标记 (紫色三角)
// 下方: Supervisor 决策时间线 (CONTINUE / REPLAN / ADAPT)

// 3. LiveBlackboardInspector.vue —— 运行时实时查看 TieredBlackboard
// 三层 Tab: GLOBAL / RUN-SHARED / WAVE-PRIVATE
// Delta 变化高亮 (黄色背景 1 秒后淡出)
// 导出 JSON 按钮
```

后端 SSE 事件追加（`server/schemas/run_schemas.py`）：
```python
# Phase 24 新增 SSE 事件类型
PLAN_DIFF_COMPUTED = "agentportcore.plan.diff"                 # PlanRegressionTest 结果
TIMELINE_WAVE_START = "agentportcore.timeline.wave_start"       # Timeline 视图用
TIMELINE_WAVE_END = "agentportcore.timeline.wave_end"
BLACKBOARD_LIVE_DELTA = "agentportcore.blackboard.live_delta"   # Live Inspector 用
```

### 8.2 Benchmark Harness — A/B Plan 对比

```python
# domain/dynamic/services/plan_benchmark_harness.py — 新增 (约 300 行)

class PlanBenchmarkHarness:
    """Phase 24: Plan 对比基准 —— 对比不同 Planner/Compiler 配置的产出质量.

    用例:
    - 对比 NativeLLMPlanner (P6) vs PlanCompiler + Reflection (P18+19)
    - 对比 Manifest V2 结构化匹配 (P20) vs 语义相似度回退
    - 对比 Direct Handoff (P21) vs 传统 DAG 重规划

    输出: BenchmarkReport —— 多维度指标对比表 + 雷达图 JSON.
    """

    async def compare(
        self,
        planner_configs: list[dict[str, Any]],
        test_queries: list[str],
        golden_plans: dict[str, DagPlan | None] = None,   # query → 金标准 Plan (可选)
        metrics: list[PlanMetric] | None = None,
    ) -> BenchmarkReport:
        metrics = metrics or [
            PlanMetric.NODE_COUNT,
            PlanMetric.WAVE_COUNT,
            PlanMetric.ESTIMATED_TOKENS,
            PlanMetric.ESTIMATED_COST,
            PlanMetric.VALIDATION_PASS_RATE,
            PlanMetric.OPTIMIZATION_GAIN,
            PlanMetric.SIMILARITY_TO_GOLDEN,
        ]
        # 对每个 query × 每个 config 跑一遍, 收集指标
        ...

class PlanMetric(str, Enum):
    NODE_COUNT = "node_count"
    WAVE_COUNT = "wave_count"
    ESTIMATED_TOKENS = "estimated_tokens"
    ESTIMATED_COST = "estimated_cost"
    VALIDATION_PASS_RATE = "validation_pass_rate"
    OPTIMIZATION_GAIN = "optimization_gain"      # WaveBalancer 优化收益
    SIMILARITY_TO_GOLDEN = "similarity_to_golden"
    REFLECTION_COVERAGE = "reflection_coverage"   # Phase 18: 多少次反思触发
    REPLAN_SUCCESS_RATE = "replan_success_rate"   # Phase 12: 重规划成功率
```

### 8.3 协议对齐：A2A / MCP / AG-UI 深度融合

```python
# Phase 24: protocol/ 层深化 —— 统一 Agent 注册 + 消息 Schema + 任务序列化

# 1. A2A 统一消息 Schema 升级 (已有 protocol/a2a.py 骨架深化)
class A2ATaskArtifact(BaseModel):
    """对齐 A2A 标准 Task Artifact 消息体."""
    task_id: str
    agent_slug: str
    status: Literal["submitted", "working", "completed", "input-required", "failed"]
    output: A2AArtifacts | None = None
    metadata: CompiledPlan | DagPlan | None = None   # Phase 24: 输出 Plan 元数据

# 2. MCP Agent 自动注册 (已有 protocol/mcp_server.py 骨架深化)
# AgentPortCore 内部 Agent 自动暴露为 MCP Server —— 外部 Agent 平台可通过 MCP 标准发现并调用
class MCPServerAdapter:
    def auto_register_internal_agents(self):
        for agent_slug, agent_cls in AgentRegistry.all():
            # 为每个内部 Agent 创建一个 MCP Tool 包装
            tools.append({
                "name": f"agentportcore.{agent_slug}.run",
                "description": agent_cls.manifest_v2.description if hasattr(agent_cls, "manifest_v2") else agent_cls.description,
                "inputSchema": agent_cls.manifest_v2.input_schema if hasattr(agent_cls, "manifest_v2") else {"type": "object"},
            })

# 3. AG-UI 任务序列化 (与 React/Next.js Agent UI 组件互操作)
class AGUISerializer:
    def serialize_run(self, run_id: str) -> AGUITaskView:
        # 将 PlanTree + DeltaCheckpoint + Blackboard 序列化为 AG-UI 标准 JSON
        # 外部 Agent UI 组件 (React Agent UI / LangGraph Studio) 可直接消费
        ...
```

### 8.4 OpenAPI Schema 同步

Phase 18–24 所有新增后端字段需要同步到前端 `generated.ts`：
```bash
cd frontend && pnpm openapi:export && openapi-typescript openapi.json -o packages/shared-lib/src/api/generated.ts
```

### 8.5 Settings 新开关

```python
# ── Phase 24: 可观测性与协议对齐 ────────────────────────────────
# 前端 PlanDiff / Timeline / Live Blackboard Inspector 对应后端开关
enable_plan_diff_api: bool = Field(default=False)
enable_timeline_api: bool = Field(default=False)
enable_live_blackboard_inspector: bool = Field(default=False)

# Benchmark
enable_plan_benchmark_harness: bool = Field(default=False)
plan_benchmark_auto_compare_on_deploy: bool = Field(default=False)

# 协议对齐
a2a_protocol_enabled: bool = Field(default=True)
mcp_auto_register_internal_agents: bool = Field(default=False)   # 生产建议开启
agui_serialization_enabled: bool = Field(default=False)
```

### 8.6 新增/修改文件清单

| 文件 | 类型 | 行数增量 |
|------|------|---------|
| `domain/dynamic/services/plan_benchmark_harness.py` | **新增** | ≈300 |
| `protocol/a2a.py` | 深化 Artifact Schema + Plan 元数据输出 | ≈80 |
| `protocol/mcp_server.py` | 自动注册内部 Agent | ≈60 |
| `protocol/agui_serializer.py` | **新增** AG-UI 序列化 | ≈120 |
| `server/schemas/run_schemas.py` | 追加 Phase 24 SSE 事件类型 | ≈20 |
| 前端 `PlanDiffViewer.vue` | **新增** | ≈150 |
| 前端 `TimelineView.vue` | **新增** | ≈200 |
| 前端 `LiveBlackboardInspector.vue` | **新增** | ≈120 |
| 前端 `BenchmarkReport.vue` | **新增** | ≈180 |
| `config/settings.py` | 追加 Phase 24 开关 | ≈20 |

---

## 九、Settings 总开关矩阵（Phase 1–24 全量汇总）

所有新开关**默认值全部为 False**，保证 Phase 1–17 生产链路零行为变化。按打开顺序推荐：先 Phase 20（Manifest V2 是 Phase 19/21 的前置依赖）→ Phase 19 → Phase 18 → Phase 21 → Phase 22 → Phase 23 → Phase 24。

| 开关 | Phase | 默认值 | 前置依赖 | 生产就绪 |
|------|-------|--------|---------|---------|
| `enable_reflection_loop` | 18 | False | `enable_supervisor_loop=True` | ✅ P18 独立开关，可单独灰度 |
| `reflection_trigger_threshold` | 18 | 0.5 | - | ✅ |
| `reflection_inject_to_adapt` | 18 | True | - | ✅ |
| `reflection_inject_to_replan` | 18 | True | - | ✅ |
| `reflection_confidence_for_override` | 18 | 0.7 | - | ✅ |
| `enable_plan_compiler` | 19 | False | `enable_supervisor_loop=True` | ✅ 编译层，无依赖 |
| `plan_compiler_strict_mode` | 19 | False | `enable_plan_compiler=True` | ✅ strict=True 时校验失败直接拒绝，False 时降级 |
| `plan_compiler_optimization_enabled` | 19 | True | `enable_plan_compiler=True` | ✅ |
| `plan_compiler_wave_balance_target` | 19 | 0.8 | - | ✅ 0.8 = wave 内节点数方差 ≤ 20% |
| `agent_manifest_v2_enabled` | 20 | False | 无（纯向后兼容） | ✅ **推荐最先打开**，是 P21 前置 |
| `agent_manifest_v2_fallback_to_v1` | 20 | True | - | ✅ |
| `agent_manifest_v2_capability_enforcement` | 20 | False | `agent_manifest_v2_enabled=True` | ✅ |
| `enable_capability_aware_replanner` | 21 | False | `agent_manifest_v2_enabled=True` | ✅ |
| `direct_handoff_enabled` | 21 | False | `enable_supervisor_loop=True` | ✅ |
| `direct_handoff_max_depth` | 21 | 2 | - | ✅ |
| `enable_plan_tree` | 22 | False | `enable_supervisor_loop=True` | ✅ |
| `plan_tree_max_depth` | 22 | 3 | - | ✅ |
| `plan_tree_delta_unified_checkpoint` | 22 | True | `enable_plan_tree=True` | ✅ |
| `enable_cost_budget_allocator` | 23 | False | `enable_plan_compiler=True` | ✅ |
| `cost_budget_per_wave_ratio` | 23 | 0.25 | - | ✅ |
| `chaos_runner_enabled_in_ci` | 23 | False | 无（仅测试） | ✅ 仅 CI/CD |
| `plan_regression_test_enabled` | 23 | False | `enable_plan_compiler=True` | ✅ 仅预发布 |
| `plan_regression_similarity_threshold` | 23 | 0.7 | - | ✅ |
| `enable_plan_diff_api` | 24 | False | - | ✅ |
| `enable_timeline_api` | 24 | False | - | ✅ |
| `enable_live_blackboard_inspector` | 24 | False | `enable_tiered_blackboard=True` | ✅ |
| `enable_plan_benchmark_harness` | 24 | False | 无（仅测试） | ✅ 仅研发 |
| `a2a_protocol_enabled` | 24 | True | 无 | ✅ 默认开启 |
| `mcp_auto_register_internal_agents` | 24 | False | `agent_manifest_v2_enabled=True` | ✅ |
| `agui_serialization_enabled` | 24 | False | 无 | ✅ |

---

## 十、落地实施路线图

### 10.1 迭代划分（按依赖关系排序）

```
Iteration 1 (Week 1-2)  — Phase 20 Agent Manifest V2 + Phase 19 Plan Compiler
   理由: Manifest V2 是 P21 前置依赖；Plan Compiler 是 P18/P22 的编译入口
   
Iteration 2 (Week 3-4)  — Phase 18 Self-Reflection Loop
   理由: 依赖 Plan Compiler 的预估指标做反思基准

Iteration 3 (Week 5-6)  — Phase 21 Capability-Aware Replanner + Direct Handoff
   理由: 依赖 Manifest V2 结构化能力匹配

Iteration 4 (Week 7-8)  — Phase 22 Plan Tree
   理由: 依赖 Plan Compiler 的 flatten 能力；独立于 P21

Iteration 5 (Week 9-10) — Phase 23 生产级加固 (Fault Injection + Cost-Aware + RegressionTest)
   理由: 所有新功能完成后做生产加固

Iteration 6 (Week 11-12) — Phase 24 可观测性 + 协议对齐 + 全量测试 + Bug 修复
   理由: 收尾阶段，前后端联调
```

### 10.2 每个 Iteration 交付物

| Iteration | 后端交付 | 前端交付 | 验收标准 |
|-----------|---------|---------|---------|
| 1 | ManifestV2 Entity + Registry 适配器 + PlanCompiler 四校验三优化 | Manifest Editor 组件 + Compiler Result 面板 | 原有 Agent 零改动即可被 V2 自动适配；Plan Compiler 编译通过率 ≥ 95% |
| 2 | SelfReflectionService + Reflection Prompt + Blackboard 注入 | Reflection Timeline Tab | 开启后执行链路延迟增加 ≤ 30%（规则层零延迟）；反思触发时 ADAPT 决策准确率提升 ≥ 20% |
| 3 | CapabilityMatchResult + DirectHandoff 路由 | Handoff Trace 时间线 | 绕过 Planner 的 Direct Handoff 平均延迟降低 ≥ 500ms |
| 4 | PlanTree + Unified DeltaCheckpoint + Unified PlanMemory | PlanTree 树形视图 | 嵌套子 Plan 可统一回放；PlanMemory 经验收集完整率 100% |
| 5 | DagChaosRunner + CostBudgetAllocator + PlanRegressionTest | Chaos Report 面板 | Chaos 测试通过率 ≥ 90%；RegressionTest 自动对比 |
| 6 | PlanBenchmarkHarness + A2A/MCP/AG-UI 深化 + Bug 修复 | PlanDiff + Timeline + Live Inspector + Benchmark Report | 协议层可被 LangGraph Studio 直接消费；生产环境零新 Bug |

### 10.3 风险控制

| 风险 | 缓解策略 |
|------|---------|
| Phase 18 QualitativeReflector 的 LLM 调用增加延迟 | Phase 9 规则层优先返回，LLM 层仅在置信度低于阈值时触发；Settings 可完全关闭 |
| Phase 20 Manifest V2 要求所有 Agent 升级 description 格式 | 提供 `fallback_to_v1()` 自动适配；未升级 Agent 继续用 Phase 4 capability_graph 语义匹配 |
| Phase 19 PlanCompiler strict_mode 拦截已有生产 Plan | 默认 strict_mode=False，只做 warning 不 block；灰度观察一周后再开 True |
| Phase 22 PlanTree 递归调用导致栈溢出 | `plan_tree_max_depth=3` 硬限制；PlanTreeNode 有 `circuit_breaker` 检测循环挂载 |
| Phase 23 CostBudgetAllocator 降级路径（跳过节点）影响最终结果 | 降级前写 Blackboard.shared 层标记；Supervisor FINISH 决策时检查是否有被跳过的关键节点 |
| Phase 24 AG-UI 序列化格式与 React Agent UI 组件不完全兼容 | 先做 round-trip 测试：序列化 → 反序列化 → 断言字段一致；与 LangGraph Studio 社区同步 schema |

---

## 十一、重复性冲突最终确认矩阵

| 候选能力 | 已有实现 | 冲突判定 | 结论 |
|---------|---------|---------|------|
| Self-Reflection 定量层 | Phase 9 MetaCognitionService | **叠加非替代** | 保留 MetaCognition 作为高频规则层；新增 QualitativeReflector 作为低频 LLM 语义层；双层统一入口 |
| Plan 校验 | Phase 6 `_parse_planner_output()` + `is_valid_topology()` | **深度增强** | 从 2 项粗校验 → 4 项细校验 + 3 项优化；Phase 6 校验作为 PlanCompiler 前置 |
| Agent 能力匹配 | Phase 4 `capability_graph.py` + 语义相似度 | **结构化升级** | 保留 capability_graph 注册能力；新增 Manifest V2 提供结构化契约；Replanner S2 双路并存：结构化精确匹配优先 → 语义相似度回退 |
| Direct Handoff | 已有 BaseAgent `build_handoff_tools()` | **运行时升级** | 现有 Tool 级 handoff 保留；新增绕过 Planner 的运行时直接路由；两者并存 |
| SubAgent 嵌套 | `base.py` SubAgent + thread_id 关联 | **统一视图** | 保留现有 SubAgent 执行引擎；新增 PlanTree 统一父子 Plan 视图 |
| 成本总量控制 | Phase 5 TokenGovernor | **分层互补** | TokenGovernor = run 级总量硬限制；CostBudgetAllocator = wave 级动态分配；两者不冲突 |
| 计划回放 | Phase 17 DeltaCheckpoint 存储 | **测试框架深化** | DeltaCheckpoint = 存储层；RegressionTest = 测试框架（用存储做 baseline 回放对比） |
| A2A/MCP 协议 | `protocol/a2a.py` + `protocol/mcp_server.py` 骨架 | **深化对齐** | 不替换现有实现，追加 CompiledPlan 元数据输出 + 内部 Agent 自动注册 |
| CausalGraph 循环检测 | Phase 16 `causal.py` | **编译前置** | CausalGraph 保留为运行时运行检测；PlanCompiler CausalOrderValidator 作为编译时前置检测 |
| DagPlanBuilder V1/V2 并存 | `dag_plan_builder.py` + `dag_plan_builder_v2.py` | **择优统一** | V2 作为唯一标准；V1 标记 `@deprecated` 待 Phase 19 完成后删除 |
| NativeLLMPlanner Phase 6 vs Phase 9 MetaCognition prompt | 两套 LLM prompt | **整合复用** | Plan Compiler 和 Self-Reflection 的 prompt 统一从 `llm_native_planner_prompts.py` 导出，不重复造 prompt |

---

## 十二、测试验收清单

### 12.1 Phase 18 Self-Reflection Loop 验收
- [ ] Unit: `QualitativeReflector._llm_reflect()` prompt 格式化正确，JSON 解析容错
- [ ] Integration: SelfReflectionService 与 SupervisorLoop supervise_node 集成调用，Blackboard.shared 层正确写入反思信号
- [ ] Integration: REFLECTION_HINT 在 ADAPT 分支 NativeLLMPlanner 重新规划时正确注入
- [ ] E2E: 构造 Agent mismatch 场景（让 DeepResearcher 做法务审核），反思触发 ADAPT 决策
- [ ] E2E: 构造计划结构缺陷场景（DAG 节点太少），反思 confidence ≥ 0.8 覆盖 Supervisor 原始决策
- [ ] E2E: Settings 默认 False 时执行链路延迟无变化（零行为变化）
- [ ] Bug: Reflection 异常不阻塞 SupervisorLoop（non-blocking 保证）

### 12.2 Phase 19 Plan Compiler 验收
- [ ] Unit: TopologyValidator 能检测无环 + depends_on 可达性
- [ ] Unit: AgentCapabilityValidator 能检测不存在的 agent_slug
- [ ] Unit: SecurityValidator 能拦截禁用组合（如 ISOLATED Agent 声明 FEDERATED 模式）
- [ ] Integration: WaveBalancer 优化前后 balance score 提升 ≥ 0.1
- [ ] Integration: CostEstimator 按 Manifest V2 pricing_tier 正确估算
- [ ] E2E: 校验失败（无环错误）→ strict_mode=False 时降级绕过，strict_mode=True 时拒绝
- [ ] E2E: PlanCompiler 输出的 CompiledPlan 正确传递给 SupervisorLoop
- [ ] Bug: 原始 DagPlan (Phase 6) 的拓扑排序结果与优化后 DagPlan 的节点执行顺序一致（不破坏原有依赖）

### 12.3 Phase 20 Agent Manifest V2 验收
- [ ] Unit: ManifestV2.from_v1_description() 从旧 description 字段自动抽取 capability
- [ ] Unit: AgentRegistry 注册 V2 Manifest 后 capability_graph 自动更新
- [ ] Integration: Replanner S2 同时支持结构化精确匹配和语义相似度回退
- [ ] E2E: 未升级的 Agent 自动 fallback_to_v1()，行为与 Phase 4 完全一致
- [ ] Bug: Manifest V2 声明的 `max_sub_plan_depth` 能正确约束 Phase 22 PlanTree 递归深度

### 12.4 Phase 21 Capability-Aware Replanner + Direct Handoff 验收
- [ ] Unit: CapabilityMatchResult 评分算法正确（成功率加权 + 能力匹配度）
- [ ] Integration: Direct Handoff 绕过 Planner 直接路由，不触发 SupervisorLoop
- [ ] E2E: Direct Handoff 失败时正确 fallback 到 BatchReplanner S2
- [ ] Bug: Direct Handoff 次数超过 `direct_handoff_max_depth` 后自动回退

### 12.5 Phase 22 Plan Tree 验收
- [ ] Unit: PlanTree.flatten_for_execution() 输出正确的扁平 DagPlan
- [ ] Integration: 子 Plan 的 DeltaCheckpoint 写入父 run_id + sub_plan_path
- [ ] Integration: PlanMemory.collect_from_plan_tree() 同时收集父子 Plan 经验
- [ ] E2E: 嵌套 3 层子 Plan 可统一回放；嵌套 4 层被硬限制拒绝
- [ ] Bug: PlanTree 递归挂载相同 sub_plan_id 时被 circuit_breaker 拦截

### 12.6 Phase 23 生产级加固验收
- [ ] Unit: DagChaosRunner 注入 timeout/fail_rate 正确
- [ ] Integration: CostBudgetAllocator.check_overrun() 触发降级路径
- [ ] E2E: PlanRegressionTest 回放 baseline Run 后输出 PlanDiff
- [ ] E2E: 构造 Agent unavailable 场景 → Phase 14 FederationCircuit OPEN → HALF_OPEN → CLOSED 全链路触发
- [ ] Bug: CostBudgetAllocator 降级时 Blackboard 正确标记，Supervisor FINISH 时检查跳过节点

### 12.7 Phase 24 可观测性 + 协议对齐验收
- [ ] Unit: PlanBenchmarkHarness 对比多 Planner 配置正确
- [ ] Integration: AGUISerializer 输出 JSON 能被 LangGraph Studio 直接消费
- [ ] Integration: MCP auto_register_internal_agents 正确生成 Tool 描述
- [ ] E2E: A2A 标准客户端能正确接收 AgentPortCore Agent 的 Artifact 消息
- [ ] Bug: Timeline SSE 事件时序不跳帧、不遗漏

---

## 十三、技术文档同步计划

### 13.1 需要更新的后端技术文档

| 文档 | 更新内容 |
|------|---------|
| `docs/architecture/cfdcha.md` | v2 → v3 架构演进；追加 Layer B PlanCompiler / Layer C SelfReflection / Layer D PlanTree / Layer E 生产加固 |
| `docs/architecture/phase18-24-design.md`（新建） | 本方案提炼后的设计文档 |
| `docs/agents/capability_graph.md` | 追加 Manifest V2 结构化能力契约；标注 V1 语义匹配为 fallback |
| `docs/planner/native_llm_planner.md` | 追加 reflection_context 参数 + REFLECTION_HINT 注入 |
| `docs/planner/supervisor_loop.md` | 追加 Self-Reflection / PlanCompiler / PlanTree / CostBudget 的集成说明 |
| `docs/planner/replanner.md` | Phase 3 Replanner 追加 Capability-Aware Replanner + Direct Handoff 章节 |
| `docs/checkpoint/delta_store.md` | 追加 sub_plan_path 字段 + PlanTree 统一回放 |
| `docs/protocol/a2a.md` | 追加 CompiledPlan 元数据输出 |
| `docs/protocol/mcp_server.md` | 追加内部 Agent 自动注册 |
| `docs/settings/reference.md` | 追加 Phase 18–24 所有新开关的详细说明 |
| `docs/testing/chaos_engineering.md`（新建） | Phase 23 DagChaosRunner 使用指南 |
| `docs/agents/manifest_v2.md`（新建） | AgentManifest V2 结构化契约 Schema + migration 指南 |

### 13.2 需要更新的前端技术文档

| 文档 | 更新内容 |
|------|---------|
| `frontend/docs/supervisor-panel.md` | 追加 Reflection Tab + CostBudget 可视化 |
| `frontend/docs/dynamic-orchestration.md` | 追加 PlanTree 树形视图 Tab |
| `frontend/docs/checkpoint-replay.md` | 追加 PlanTree 统一回放视图 |
| `frontend/docs/causal-graph-canvas.md` | 追加 PlanCompiler 四校验节点状态 |
| `frontend/docs/api-reference.md` | Phase 24 OpenAPI 同步后更新 |

### 13.3 需要删除/废弃的文档

| 文档 | 原因 | 替代 |
|------|------|------|
| `docs/planner/dag_plan_builder_v1.md` | V1 标记 @deprecated，Phase 19 完成后删除 | V2 已在 `docs/planner/dag_plan_builder_v2.md` |
| `docs/agents/description-free-text.md` | Phase 20 Manifest V2 上线后，自由文本 description 仅保留 fallback 角色 | `docs/agents/manifest_v2.md` |

---

## 十四、Bug 修复清单

以下是 Phase 1–17 代码库中已发现但尚未修复的 Bug，纳入 Phase 24 Iteration 统一修复：

| Bug | 文件 | 严重程度 | 修复方案 |
|-----|------|---------|---------|
| DagPlanBuilder V1/V2 并存但 V1 偶尔被旧调用路径引用 | `dag_plan_builder.py` | 中 | Phase 19 完成后在 V1 入口加 `warnings.warn("V1 deprecated, use V2")` 并排查所有调用路径 |
| MetaCognition LLM 层 prompt 与 Phase 18 Reflection Prompt 重复 | `meta_cognition.py` | 低 | Phase 18 统一 prompt 从 `llm_native_planner_prompts.py` 导出 |
| DeltaCheckpoint 恢复时 sub_plan_run_id 关联查询缺失 | `delta_store.py` | 中 | Phase 22 追加 sub_plan_path 统一索引 |
| FederationCircuit v2 在 Circuit OPEN 后 fallback Agent 选择不看 capability_graph | `federation_circuit_v2.py` | 中 | Phase 21 Capability-Aware Replanner 集成后自动修复 |
| NativeLLMPlanner ADAPT 分支重新规划时 Blackboard 摘要未注入 | `llm_native_planner.py` | 低 | Phase 18 REFLECTION_HINT 注入时一并注入 Blackboard 摘要 |
| `dynamic_execution_mode.py` 在 FEDERATED 模式下 `federation_router.py` 的错误被静默吞掉 | `dynamic_execution_mode.py` | 高 | 追加 `logger.exception()` 在 except 块中，并向 Blackboard.shared 写入错误标记 |
| Phase 7 LLM Conditional 降级路径在 `enable_llm_conditional=False` 时会让 DagExecutor 跳过条件节点但不写 Blackboard 说明 | `llm_conditional_evaluator.py` | 低 | 追加 `blackboard.put(node_id + "_conditional_skipped_by_policy", reason, tier="run")` |
| PlanMemory 过期机制无硬上限 —— 高频 Run 会让 PlanMemory 无限增长 | `plan_memory.py` | 中 | 追加 `PlanMemory.retention_days` Settings（默认 30）+ 后台定时清理 |
| SupervisorLoop 最大迭代次数硬编码为 20，某些 L4/L5 复杂场景会误杀 | `planner_agent.py` | 中 | 改为 Settings 开关 `supervisor_loop_max_iterations`（默认 20，可按 complexity_level 自动调整） |
| Frontend CausalGraphCanvas 在节点数 > 50 时渲染卡顿 | `CausalGraphCanvas.vue` | 中 | Phase 24 追加 AntV G6 虚拟化渲染 + 节点懒加载 |

---

## 十五、总结与后续扩展

### 15.1 本方案交付总览

| 维度 | 数量 | 说明 |
|------|------|------|
| Phase 新增 | 7 (P18–P24) | 零重复 P1–P17 已落地内容 |
| 新增后端模块 | 10 个 | self_reflection / plan_compiler / cost_budget_allocator / dag_chaos_runner / plan_regression_test / plan_benchmark_harness / plan_tree / agui_serializer + Manifest V2 + Direct Handoff |
| 新增后端实体 | 14 类 | WaveReflection / CompiledPlan / PlanValidationReport / PlanOptimizationReport / AgentManifestV2 / CapabilitySpec / DirectHandoffRequest / PlanTreeNode / PlanTree / FaultScenario / WaveBudget / PlanDiff / PlanRegressionReport / BenchmarkReport |
| 修改后端文件 | 12 个 | planner_agent / batch_replanner / llm_native_planner / meta_cognition / federation_circuit_v2 / dynamic_execution_mode / delta_store / plan_memory / causal.py / dag_plan_builder_v2 / a2a.py / mcp_server.py + settings.py |
| 新增前端组件 | 7 个 | ManifestEditor / PlanCompilerResult / ReflectionTimeline / PlanDiffViewer / TimelineView / LiveBlackboardInspector / BenchmarkReport |
| 修改前端文件 | 8 个 | SupervisorPanel / DynamicOrchestration / CausalGraphCanvas / TieredBlackboardPanel / CheckpointReplayPanel + stores + generated.ts + openapi 配置 |
| Settings 新增开关 | 30 个 | 全部默认 False |
| Bug 修复 | 10 项 | Phase 24 Iteration 统一修复 |

### 15.2 CFDCHA v3 能力阶梯

```
Phase 1–5:   能规划执行 (L1-L5 复杂度判定 + 三层 Agent 选择 + Replanner S1-S4 + CapabilityGraph + PlanMemory)
Phase 6–10:  规划器智能化 (NativeLLMPlanner + LLM Conditional + Dynamic Append + MetaCognition + Federation Plan)
Phase 11–17: 循环执行加固 (SupervisorLoop + BatchReplanner + TieredBlackboard + FederationCircuit v2 + DynamicExecutionMode + CausalGraph + DeltaCheckpoint)
Phase 18–24: 编译反思契约嵌套 (SelfReflection + PlanCompiler + ManifestV2 + CapabilityAware + Direct Handoff + PlanTree + 生产加固 + 协议对齐)
```

### 15.3 后续扩展预留

Phase 18–24 中已预留以下接口，等待未来迭代扩展：
- **QualitativeReflector** 已定义混合推理接口（规则层 + 语义层），未来可追加 DeepAgents Adapter 做多模态反思
- **PlanCompiler** 已预留 LangGraph StateGraph 编译钩子，未来可直接输出 Subgraph 并与 LangGraph Studio 集成
- **AgentManifest V2** 已预留 `capability_dependencies` 字段，未来可表达 Agent 间的依赖 DAG（替代现有 FederationPlan 硬编码）
- **PlanTree** 已定义 `flatten_for_execution()` 接口，未来可编译为 LangGraph 嵌套 StateGraph 做真正的编译时合并
- **PlanRegressionTest** 已预留 `golden_plans` 金标准对比，未来可接入 LangSmith / DeepAgents Eval 做大规模自动评估
- **AG-UI Serializer** 已预留 React Agent UI 组件兼容，未来可直接对接 LangGraph Studio 可视化 Studio

---

> **文档版本**：v1.0 | **创建日期**：2026-11-01 | **承接基线**：Phase 1–17 全部已落地
> **前置文档**：`20261030`（Phase 1–5）、`20261031-1`（Phase 6–10）、`20261031-2`（Phase 11–17）
> **技术栈锁定**：后端 LangGraph ≥0.2.6 + LangChain ≥0.3 + DeepAgents Adapter + Pydantic ≥2.8 + asyncpg；前端 TS ≥5.6 + Vue 3.4+ + Pinia 2.2+ + Vite 6+ + Element Plus 2.8+
> **设计原则**：后端 > 前端，整体性 > 局部性，Settings 默认 False，增量式扩展，向后兼容