# 统一 LangGraph Orchestrator 实施方案

> 定位：中大型多Agent平台自主规划终极架构
> 核心范式：LangGraph PlanAndExecute 官方范式统一所有复杂度层级
> 原则：实用为主 · 官方优先+自研补充 · PG统一存储 · Redis可选缓存 · 避免硬编码 · 避免过度设计

---

## 一、现状诊断

### 1.1 三套并行体系互不相通

经过全量代码调研，当前项目存在三套独立的多Agent自主规划体系，共享Agent注册表但各自独立规划、独立执行、独立持久化：

| 体系 | 核心入口 | 架构范式 | 复杂度处理 |
|------|----------|----------|------------|
| Swarm V20 | `agents/swarm_v20/swarm.py:109` | 轻量StateGraph + route_node单次复杂度路由 | 4档分流（L1串行→L2/L3单target→L3/L4多target Send→L4 deep_agent占位） |
| DAG Plan | `domain/entities/dag.py:234` + `dag_exec.py:300` | 显式DagPlan（nodes+waves） + 拓扑Wave执行 + LLM重规划 | NativeLLMPlanner生成DAG → DagPlanBuilderV2 Wave分批 → execute_dag_with_replan失败重规划 |
| PlanAndExecute | `planning/unified_planner.py:351` | LangGraph官方PlanAndExecute范式 | planner→Send并行执行→evaluate→reflection分级反思循环 |

### 1.2 核心架构缺陷

1. **规划不统一**：三套体系各自有规划入口，由32个settings特性开关分散控制，无单一真相源
2. **复杂度判定分裂**：Swarm用MetaAgentRouterV2、DAG Plan用complexity_estimator、PlanAndExecute无前置判定
3. **状态模型分裂**：SwarmState / DagPlan / PlanState 三套完全独立的状态定义
4. **执行引擎分裂**：Swarm走LangGraph Pregel、DAG Plan走自研asyncio wave executor、PlanAndExecute走LangGraph Pregel
5. **复杂问题能力碎片化**：PlanAndExecute有反思循环但不会触发DAG Plan的节点级重规划，DAG Plan有`llm_conditions`字段但执行层不处理，Swarm V20的deep_agent是空壳
6. **重复造轮子**：自研wave拓扑引擎（`dag_exec.py:75`）与LangGraph Send并行语义完全重叠；自研checkpoint初始化（三处独立建连接）

### 1.3 复杂度处理能力矩阵

| 复杂场景 | 现状覆盖 | 能力来源 |
|----------|----------|----------|
| 单Agent简单问答 | ✅ 三者都能 | Swarm route → direct_run |
| 2-3 Agent串行协作 | ⚠️ 仅Swarm V20 L2 | route_node单次判定 |
| 4-8 Agent并行+Wave依赖 | ⚠️ DAG Plan能但条件分支不生效 | NativeLLMPlanner + execute_dag_waves |
| 超复杂10+Agent+动态重规划 | ❌ 三者局部能力无法协同 | PlanAndExecute有反思但不联动 |
| 深度嵌套子Agent | ❌ 占位未实现 | Swarm V20 deep_agent Phase 3 |
| 条件分支路由 | ❌ 定义了llm_conditions但未执行 | NativeLLMPlanner prompt中有 |
| 联邦远程Agent透明调度 | ⚠️ 仅Swarm V20扫描注册 | scan_remote_agents |
| 失败自动恢复+增量修正 | ⚠️ DAG Plan有3次replan | execute_dag_with_replan |

---

## 二、目标架构

### 2.1 设计原则

1. **LangGraph官方优先**：只保留一套StateGraph，用PlanAndExecute官方范式统一所有复杂度层级
2. **PG+Redis统一**：PG做持久化真相源，Redis做配置热缓存 + checkpoint Blob二级缓存
3. **复杂度驱动统一路由**：入口单点LLM判定复杂度，路由到同一Orchestrator的不同执行模式
4. **消除重复造轮子**：删除自研DAG wave执行器，用LangGraph Send/Pregel原生并行
5. **渐进式迁移**：保留现有Agent图不动，只重构编排层

### 2.2 架构全景图

```
用户请求
  │
  ▼
┌─────────────────────────────────────────────────────────────┐
│  ① ComplexityEvaluator (统一LLM判定)                         │
│    - LangGraph ChatModel.with_structured_output              │
│    - 输出: ComplexityLevel(L1~L4) + 完整任务分解提示          │
│    - PG: complexity_history表记录判定基线                     │
└──────────────────────┬──────────────────────────────────────┘
                       │
          ┌────────────┼────────────┐
          ▼            ▼            ▼
    L1 直接执行    L2 简单Plan    L3/L4 完整PlanAndExecute
    (单Agent)      (2-3 Agent)   (Planner→Execute→Evaluate→Reflect)
          │            │            │
          └────────────┼────────────┘
                       ▼
┌─────────────────────────────────────────────────────────────┐
│  ② UnifiedOrchestrator (唯一LangGraph StateGraph)             │
│                                                             │
│  StateGraph(OrchestratorState)                               │
│  ├── START → complexity_eval                                │
│  ├── complexity_eval → [direct_run | plan_simple | plan_full]│
│  ├── direct_run → _invoke_agent → END                       │
│  ├── plan_simple → _planner_basic → _execute_waves → END    │
│  └── plan_full → planner → execute_loop → evaluate ─┐      │
│                              ↑              │          │      │
│                              └── reflect ←──┘          │      │
│                                                         ▼      │
│                                                       END    │
│                                                             │
│  并行执行: LangGraph Send 动态分发已就绪任务                  │
│  失败重规划: _execute_waves / execute_loop 节点内集成 replan  │
│  条件路由: llm_conditions → ConditionalEdge 动态分支        │
│  反思分级: S1增量 / S2中改 / S3全量 (复用现有reflection逻辑)  │
│  深度嵌套: deep_agent = 递归调用 + 隔离 thread_id             │
│  联邦调度: Planner纳入远程Agent → execute_loop自动分发       │
└──────────────────────┬──────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│  ③ AgentExecutor (统一子图调用层)                             │
│    - 复用 BaseAgent.get_graph() 现有实现                     │
│    - GraphRegistry 缓存 (已有) + Redis Pub/Sub 跨节点失效    │
│    - 统一 tool_acl 裁剪 + handoff_tools 管理                  │
│    - OTel Span 统一构建 (六层追踪)                            │
└─────────────────────────────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│  ④ 基础设施层                                                 │
│    - AsyncPostgresSaver (共享连接池, 不再三处独立初始化)       │
│    - Redis: 配置热缓存 + checkpoint Blob 二级缓存             │
│    - OTel: Span六层 + Metrics(任务级) + Logs                  │
│    - PG表统一: agent_registry / task_runs / checkpoints /     │
│                 plan_history / complexity_history             │
└─────────────────────────────────────────────────────────────┘
```

### 2.3 关键设计决策

#### 决策1：PlanAndExecute范式统一所有复杂度层级

Swarm V20的route_node是"一次性路由"——决定完就走到底，没有中间动态调整能力。PlanAndExecute的 planner→execute→evaluate→reflect 循环天然支持：
- 简单任务走 planner 直接出 plan → execute → end
- 复杂任务走反思迭代
- 失败时自动触发 reflection → 局部重规划（S1）或全量重规划（S3）

这是处理复杂问题能力的核心载体。

#### 决策2：LLM with_structured_output 替换启发式复杂度判定

当前 `complexity_estimator.py` 用关键词+embedding扩散度启发式，误判率高。切到LLM：

```python
# 替换 domain/dynamic/services/complexity_estimator.py
from pydantic import BaseModel, Field
from langchain_core.prompts import ChatPromptTemplate
from typing import Literal

class ComplexityAssessment(BaseModel):
    level: Literal["L1", "L2", "L3", "L4"] = Field(description="复杂度等级: L1单Agent直接回答, L2简单多Agent, L3需要并行Wave, L4超复杂需要反思迭代")
    subtask_count: int = Field(description="预估需要的子任务数")
    needs_parallel: bool = Field(description="是否需要并行执行")
    needs_reflection: bool = Field(description="是否需要反思迭代")
    needs_deep_search: bool = Field(description="是否需要深度研究(deep_agent)")
    target_agents: list[str] = Field(description="建议调用的Agent slug列表")
    reasoning: str = Field(description="判定理由, <120字")

class ComplexityEvaluator:
    def __init__(self, llm_gateway):
        self._llm_gateway = llm_gateway
        self._prompt = ChatPromptTemplate.from_messages([
            ("system", COMPLEXITY_SYSTEM_PROMPT),
            ("human", "{query}"),
        ])
        self._chain = self._prompt | self._llm_gateway.get_chat_model(temperature=0.0).with_structured_output(ComplexityAssessment)

    async def evaluate(self, query: str) -> ComplexityAssessment:
        return await self._chain.ainvoke({"query": query})
```

#### 决策3：删除自研Wave执行器，完全依赖LangGraph Send

当前 `dag_exec.py:75` 的 `_execute_dag_waves` 用asyncio wave信号量控制并行，但LangGraph Send本身就是wave语义的原生实现：
- PlanAndExecute的`execute_loop_router`已实现"动态Send分发就绪任务 + barrier同步"
- 删除自研wave执行器后消除约200行重复代码
- 获得LangGraph Pregel级别的checkpoint/中断恢复
- 获得LangGraph原生的并行拓扑正确性保证

#### 决策4：Redis集成策略

| Redis Key 模式 | 用途 | TTL | 失效机制 |
|---------------|------|-----|----------|
| `agentportcore:config:parallel_groups` | 替代30s TTL内存缓存 | 5s | PG写入后Redis Pub/Sub通知各节点invalidate |
| `agentportcore:config:agent_registry` | Agent注册表热缓存 | 10s | Pub/Sub invalidate |
| `agentportcore:checkpoint:blob:{thread_id}` | Checkpoint Blob大对象二级缓存 | 与PG一致 | 读取先查Redis，miss再查PG，写入同时写两者 |
| `agentportcore:graph_registry:{agent_id}:{ctx_hash}` | GraphRegistry跨节点缓存 | 进程生命周期 | Pub/Sub invalidate |
| `agentportcore:lock:run:{run_id}` | 分布式执行锁 | 30s | 正常完成时主动释放，超时自动过期 |

#### 决策5：OrchestratorState 统一状态模型

```python
from typing import TypedDict, Any, Literal
from langchain_core.messages import AnyMessage

class OrchestratorState(TypedDict, total=False):
    # ── 输入 ──
    query: str
    conversation_history: list[AnyMessage]
    thread_id: str
    
    # ── 复杂度评估 ──
    complexity_level: Literal["L1", "L2", "L3", "L4"]
    complexity_subtask_count: int
    complexity_needs_parallel: bool
    complexity_needs_reflection: bool
    complexity_needs_deep_search: bool
    complexity_target_agents: list[str]
    complexity_reasoning: str
    
    # ── 执行模式 ──
    execution_mode: Literal["direct_run", "simple_plan", "full_plan", "deep_nested"]
    
    # ── Plan (L2~L4) ──
    plan: dict[str, Any]
    task_results: dict[str, Any]
    
    # ── PlanAndExecute 循环状态 ──
    iteration: int
    max_iterations: int
    evaluation_score: float
    evaluation_feedback: str
    
    # ── 条件分支运行时状态 ──
    condition_decisions: dict[str, str]
    
    # ── 深度嵌套子Agent运行时状态 ──
    nested_depth: int
    nested_results: list[dict[str, Any]]
    
    # ── 统一输出 ──
    final_answer: str
    messages: list[AnyMessage]
```

---

## 三、UnifiedOrchestrator 核心实现

### 3.1 StateGraph结构

```python
# engine/src/agentportcore/engine/orchestrator/unified_orchestrator.py

from langgraph.graph import StateGraph, START, END
from langgraph.types import Command, Send
from langchain_core.messages import HumanMessage

def build_unified_orchestrator() -> CompiledStateGraph:
    sg = StateGraph(OrchestratorState)

    # ── 节点定义 ──
    sg.add_node("complexity_eval", complexity_eval_node)
    sg.add_node("direct_run", direct_run_node)
    sg.add_node("planner_simple", planner_simple_node)
    sg.add_node("planner_full", planner_full_node)
    sg.add_node("execute_waves", execute_waves_node)           # Send 动态分发
    sg.add_node("planner_and_execute_loop", lambda s: None)     # Pregel Send target router
    sg.add_node("_execute_single_task", _execute_single_task_node)
    sg.add_node("evaluate", evaluate_node)
    sg.add_node("reflect", reflect_node)
    sg.add_node("deep_dispatch", deep_dispatch_node)

    # ── 边定义 ──
    sg.add_edge(START, "complexity_eval")

    sg.add_conditional_edges(
        "complexity_eval",
        _route_by_complexity,
        {
            "direct_run": "direct_run",
            "plan_simple": "planner_simple",
            "plan_full": "planner_full",
            "deep_nested": "deep_dispatch",
        },
    )

    sg.add_edge("direct_run", END)
    sg.add_edge("planner_simple", "execute_waves")
    sg.add_edge("execute_waves", END)

    sg.add_edge("planner_full", "planner_and_execute_loop")

    sg.add_conditional_edges(
        "planner_and_execute_loop",
        execute_loop_router,
        {
            "_execute_single_task": "_execute_single_task",
            "evaluate": "evaluate",
        },
    )
    sg.add_edge("_execute_single_task", "planner_and_execute_loop")

    sg.add_conditional_edges(
        "evaluate",
        _should_end_or_reflect,
        {
            "reflect": "reflect",
            "end": END,
        },
    )
    sg.add_edge("reflect", "planner_and_execute_loop")

    sg.add_edge("deep_dispatch", END)

    # ── Checkpointer ──
    checkpointer = _get_shared_checkpointer()
    compiled = sg.compile(checkpointer=checkpointer)

    # ── OTel 附加 ──
    _attach_otel(compiled)
    return compiled
```

### 3.2 复杂度路由逻辑

```python
def _route_by_complexity(state: OrchestratorState) -> str:
    level = state.get("complexity_level", "L1")
    needs_reflection = state.get("complexity_needs_reflection", False)
    needs_deep_search = state.get("complexity_needs_deep_search", False)

    if needs_deep_search and level == "L4":
        return "deep_nested"
    if level == "L1":
        return "direct_run"
    if level == "L2":
        return "plan_simple"
    # L3 or L4 without deep_search → full PlanAndExecute
    return "plan_full"
```

### 3.3 关键节点实现

#### complexity_eval_node — 统一复杂度判定入口

```python
async def complexity_eval_node(state: OrchestratorState, config: RunnableConfig | None = None) -> dict[str, Any]:
    query = state.get("query", "")
    settings = get_settings()
    evaluator = ComplexityEvaluator(llm_gateway)

    try:
        assessment = await evaluator.evaluate(query)
    except Exception as exc:
        logger.warning(f"[complexity_eval] LLM failed, fallback L1: {exc}")
        assessment = ComplexityAssessment(
            level="L1", subtask_count=1, needs_parallel=False,
            needs_reflection=False, needs_deep_search=False,
            target_agents=["chatbot"], reasoning=f"fallback: {exc}",
        )

    # 记录到PG complexity_history表（异步fire-and-forget）
    try:
        asyncio.get_event_loop().create_task(
            _record_complexity_history(query, assessment)
        )
    except Exception:
        pass

    return {
        "complexity_level": assessment.level,
        "complexity_subtask_count": assessment.subtask_count,
        "complexity_needs_parallel": assessment.needs_parallel,
        "complexity_needs_reflection": assessment.needs_reflection,
        "complexity_needs_deep_search": assessment.needs_deep_search,
        "complexity_target_agents": assessment.target_agents,
        "complexity_reasoning": assessment.reasoning,
    }
```

#### execute_waves_node — 简单Plan的Send并行执行

```python
async def execute_waves_node(state: OrchestratorState) -> Command:
    plan = state.get("plan", {})
    done = set(state.get("task_results", {}).keys())
    executable = plan.get("executable_tasks", [])  # 已自动过滤dep未就绪的

    if not executable:
        return Command(goto=END)

    sends = []
    for task in executable:
        deps = {
            dep: state["task_results"][dep]
            for dep in task.get("depends_on", [])
            if dep in state.get("task_results", {})
        }
        sends.append(
            Send(
                "_execute_single_task",
                {
                    "task": task,
                    "dependency_results": deps,
                    "query": state.get("query", ""),
                    "task_type": "simple_plan",
                },
            )
        )

    return Command(
        goto=sends,
        update={"active_wave": [t["task_id"] for t in executable]},
    )
```

#### _execute_single_task_node — 统一子任务执行（含条件路由 + 失败重规划）

```python
async def _execute_single_task_node(state: dict[str, Any]) -> dict[str, Any]:
    task = state["task"]
    task_type = state.get("task_type", "full_plan")

    # ── 条件路由检查 ──
    condition_expr = task.get("condition_expr") or task.get("llm_condition")
    if condition_expr:
        decision = await _eval_condition(condition_expr, state.get("dependency_results", {}))
        if decision != "proceed":
            return {
                "task_results": {task["task_id"]: f"SKIPPED (condition: {decision})"},
                "condition_decisions": {task["task_id"]: decision},
            }

    # ── Agent调用 ──
    ar = await create_agent_registry()
    agent_slug = task["agent_slug"]

    # 联邦Agent处理
    if await ar.is_federation_agent(agent_slug):
        result = await _call_federation_agent(agent_slug, task, state)
    else:
        agent_graph = await ar.get_compiled_graph(agent_slug)
        prompt = _build_task_prompt(task, state)
        result = await agent_graph.ainvoke(
            {"messages": [HumanMessage(content=prompt)]},
            config={"configurable": {"thread_id": f"task_{task['task_id']}_{state.get('query', '')[:8]}"}},
        )

    return {"task_results": {task["task_id"]: _extract_text(result)}}
```

#### deep_dispatch_node — 深度嵌套子Agent

```python
async def deep_dispatch_node(state: OrchestratorState) -> Command:
    nested_depth = state.get("nested_depth", 0)
    max_depth = get_settings().deep_agent_max_depth  # 默认3

    if nested_depth >= max_depth:
        logger.warning(f"[deep_dispatch] max nested depth reached ({max_depth}), force end")
        return Command(goto=END, update={"final_answer": state.get("final_answer", "")})

    query = state.get("query", "")

    # 递归调用UnifiedOrchestrator，使用子thread_id
    sub_thread_id = f"{state.get('thread_id', 'main')}::deep_{nested_depth}"
    sub_config = {"configurable": {"thread_id": sub_thread_id}}

    sub_orchestrator = build_unified_orchestrator()
    sub_initial_state = {
        "query": query,
        "thread_id": sub_thread_id,
        "nested_depth": nested_depth + 1,
    }

    try:
        sub_result = await sub_orchestrator.ainvoke(sub_initial_state, config=sub_config)
    except Exception as exc:
        logger.error(f"[deep_dispatch] nested orchestrator failed: {exc}")
        sub_result = {"final_answer": f"[Deep Agent Error] {exc}"}

    nested_results = list(state.get("nested_results", []))
    nested_results.append({
        "depth": nested_depth + 1,
        "result": sub_result.get("final_answer", ""),
        "sub_thread_id": sub_thread_id,
    })

    # 汇总deep结果回final_answer
    summary = await _synthesize_nested_results(query, nested_results)
    return Command(
        goto=END,
        update={
            "final_answer": summary,
            "nested_results": nested_results,
        },
    )
```

---

## 四、TaskPlan 模型扩展

为统一承载所有复杂度层级的Plan，在现有 `TaskPlan` 基础上补充条件路由和IO映射能力：

```python
# planning/models.py 扩展

from pydantic import BaseModel, Field
from typing import Literal

class TaskCondition(BaseModel):
    """LLM条件路由定义"""
    task_id: str
    branches: dict[str, str] = Field(description="分支选项: {'proceed': 正常执行, 'skip': 跳过, 'alt_task': 替代任务ID}")
    hint: str = Field(description="人类可读的条件描述")

class TaskIOBinding(BaseModel):
    """任务IO映射"""
    input_key: str = Field(description="前置任务输出键")
    output_key: str = Field(description="当前任务消费键")
    transform: str | None = Field(default=None, description="可选的简单转换表达式")

class TaskPlan(BaseModel):
    """统一Plan模型 — 承载L2~L4所有规划场景"""
    tasks: list[Task]
    synthesis_task_id: str = Field(description="最终综合任务ID")

    # ── 扩展: 条件路由 ──
    conditions: list[TaskCondition] = Field(default_factory=list)

    # ── 扩展: IO映射 (替代 DagPlan.input_mapping) ──
    io_bindings: list[TaskIOBinding] = Field(default_factory=list)

    # ── 扩展: 元数据 ──
    complexity_level: Literal["L2", "L3", "L4"] = Field(default="L2")
    planner_source: Literal["llm_structured", "baseline_adapt", "rule_based"] = Field(default="llm_structured")
    federation_agents: list[str] = Field(default_factory=list, description="plan中包含的联邦远程Agent")
```

---

## 五、ComplexityEvaluator Prompt 体系

```python
COMPLEXITY_SYSTEM_PROMPT = """你是一个多Agent任务复杂度评估器。

Agent能力清单:
{agent_capabilities}

复杂度等级定义:
- L1: 单Agent即可直接回答, 无需分解, 无并行需求
- L2: 需要2-3个Agent串行协作, 简单线性流程
- L3: 需要4-8个Agent, 有并行Wave依赖, 可能需要条件分支
- L4: 超复杂任务, 需要反思迭代或深度嵌套研究, 动态重规划概率高

评估原则:
1. 优先选最低能覆盖需求的等级 (避免过度分配Agent)
2. subtask_count必须≥实际需要的最少步骤数
3. needs_deep_search=True时自动提升为deep_nested模式
4. 每个target_agent必须在能力清单中存在
"""

COMPLEXITY_PROMPT_TEMPLATE = """请评估以下用户任务的复杂度。

用户任务:
{query}

请输出JSON格式的评估结果。"""
```

---

## 六、基础设施统一

### 6.1 Checkpointer 共享连接池

**现状问题**：Swarm V20、PlanAndExecute（unified_planner.py）各自独立初始化AsyncPostgresSaver，三处独立psycopg连接。

**统一方案**：

```python
# engine/src/agentportcore/engine/infrastructure/checkpoint/shared_checkpointer.py

import asyncio
from psycopg import AsyncConnectionPool
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

_shared_pool: AsyncConnectionPool | None = None
_shared_saver: AsyncPostgresSaver | None = None
_lock = asyncio.Lock()

async def get_shared_checkpointer() -> AsyncPostgresSaver:
    global _shared_pool, _shared_saver
    if _shared_saver is not None:
        return _shared_saver

    async with _lock:
        if _shared_saver is not None:
            return _shared_saver

        from agentportcore.engine.config.settings import get_settings
        s = get_settings()
        url = s.database_url.replace("postgresql+asyncpg://", "postgresql://")
        url = url.replace("postgresql+psycopg://", "postgresql://")

        _shared_pool = AsyncConnectionPool(
            conninfo=url, min_size=2, max_size=s.checkpointer_pool_max_size or 8,
        )
        await asyncio.wait_for(_shared_pool.open(), timeout=5.0)

        async with _shared_pool.connection() as conn:
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS checkpoint_blobs (
                    thread_id TEXT, checkpoint TEXT, blob BYTEA,
                    PRIMARY KEY (thread_id, checkpoint)
                )
            """)

        _shared_saver = AsyncPostgresSaver(conn=_shared_pool)
        logger.info(f"[checkpointer] shared pool connected (min=2, max={_shared_pool.max_size})")
        return _shared_saver
```

### 6.2 Redis 集成

```python
# engine/src/agentportcore/engine/infrastructure/cache/redis_cache.py

import redis.asyncio as redis_async
from agentportcore.engine.config.settings import get_settings

_redis_client: redis_async.Redis | None = None
_pubsub_client: redis_async.Redis | None = None

async def get_redis() -> redis_async.Redis | None:
    global _redis_client
    if _redis_client is not None:
        return _redis_client

    s = get_settings()
    if not s.redis_url:
        return None

    _redis_client = redis_async.from_url(s.redis_url, decode_responses=False)
    await _redis_client.ping()
    logger.info(f"[redis] connected to {s.redis_url}")
    return _redis_client

async def invalidate_config_cache(key_pattern: str) -> None:
    """写入PG配置表后，通过Redis Pub/Sub通知所有节点invalidate本地缓存"""
    r = await get_redis()
    if r is None:
        return
    channel = "agentportcore:config:invalidate"
    await r.publish(channel, key_pattern)

async def checkpoint_blob_get(thread_id: str, checkpoint: str) -> bytes | None:
    """Checkpoint Blob 二级缓存读取"""
    r = await get_redis()
    if r is None:
        return None
    key = f"agentportcore:checkpoint:blob:{thread_id}:{checkpoint}"
    return await r.get(key)

async def checkpoint_blob_set(thread_id: str, checkpoint: str, blob: bytes) -> None:
    """Checkpoint Blob 二级缓存写入"""
    r = await get_redis()
    if r is None:
        return
    key = f"agentportcore:checkpoint:blob:{thread_id}:{checkpoint}"
    await r.set(key, blob, ex=3600)
```

### 6.3 GraphRegistry 跨节点缓存失效

```python
# 在现有 BaseAgent.graph_registry 基础上增加 Redis Pub/Sub 监听

async def setup_graph_registry_pubsub() -> None:
    """启动Redis Pub/Sub监听，收到config:invalidate消息时清除本地graph_registry"""
    r = await get_redis()
    if r is None:
        return

    pubsub = r.pubsub()
    await pubsub.subscribe("agentportcore:graph_registry:invalidate")

    async for message in pubsub.listen():
        if message["type"] == "message":
            cache_key = message["data"]
            graph_registry.pop(cache_key, None)
            logger.debug(f"[graph_registry] invalidated via pubsub: {cache_key}")
```

---

## 七、PG表统一规划

### 7.1 新增表

```sql
-- 复杂度历史表: 记录每次LLM复杂度判定结果，用于后续基线复用
CREATE TABLE IF NOT EXISTS agentportcore.complexity_history (
    id BIGSERIAL PRIMARY KEY,
    query_hash TEXT NOT NULL,
    query_text TEXT NOT NULL,
    level TEXT NOT NULL CHECK (level IN ('L1','L2','L3','L4')),
    subtask_count INT,
    needs_parallel BOOLEAN,
    needs_reflection BOOLEAN,
    needs_deep_search BOOLEAN,
    target_agents TEXT[],
    reasoning TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    INDEX idx_query_hash (query_hash)
);

-- 统一执行任务表: 替代散落的run表，承载所有复杂度层级的执行记录
CREATE TABLE IF NOT EXISTS agentportcore.task_runs (
    id BIGSERIAL PRIMARY KEY,
    run_id TEXT NOT NULL UNIQUE,
    thread_id TEXT NOT NULL,
    query_hash TEXT NOT NULL,
    complexity_level TEXT NOT NULL,
    execution_mode TEXT NOT NULL,
    plan_data JSONB,
    results JSONB,
    status TEXT NOT NULL,
    iteration INT DEFAULT 0,
    final_score REAL,
    started_at TIMESTAMPTZ DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    duration_ms BIGINT,
    agent_slugs TEXT[],
    INDEX idx_run_thread (thread_id),
    INDEX idx_run_status (status),
    INDEX idx_run_complexity (complexity_level)
);
```

### 7.2 复用现有表

| 现有表 | 用途变化 |
|--------|----------|
| `parallel_groups_v20` | 保留 + Redis Pub/Sub 热缓存 |
| `agent_registry` | 复用 + 增加 federation_agents 字段 |
| `checkpoints` (AsyncPostgresSaver自动管理) | 不变，Blob存Redis二级缓存 |
| `plan_history` (PlanMemory基线存储) | 复用 + 与 complexity_history 联动做相似query基线匹配 |

---

## 八、渐进式迁移计划

### Phase 1: UnifiedOrchestrator 灰度上线（1周）

**目标**：新增入口，不删代码，Swarm V20和DAG Plan作为fallback

```
改动清单:
✅ 新增 orchestrator/unified_orchestrator.py — 完整UnifiedOrchestrator图
✅ 新增 infrastructure/checkpoint/shared_checkpointer.py — 共享连接池
✅ 新增 infrastructure/cache/redis_cache.py — Redis集成
✅ 替换 domain/dynamic/services/complexity_estimator.py → ComplexityEvaluator LLM版
✅ 扩展 planning/models.py — TaskPlan增加conditions/io_bindings
✅ settings.py 新增 unified_orchestrator_mode = on 特性开关
✅ 入口路由层: engine/server/routers/core.py + application/engine_orchestrator.py
  - 先到UnifiedOrchestrator → 分流 → 若复杂度判定失败则fallback到Swarm V20
✅ OTel六层Span覆盖新增节点
```

**关键验证**：
- 灰度10%流量到UnifiedOrchestrator，观察3天
- 对比同query的复杂度判定结果与旧方案的差异率
- Checkpoint恢复测试

### Phase 2: 切主流量 + 删除自研Wave执行器（2周）

**目标**：所有执行走UnifiedOrchestrator，删除重复造轮子

```
改动清单:
✅ settings.unified_orchestrator_mode = on (全量)
✅ 删除 dag_exec.py:_execute_dag_waves 及其调用方引用
✅ 重写 dag_exec.py:execute_dag_with_replan → 内部调用 reflect_node 逻辑
✅ NativeLLMPlanner 能力合并进 planner_node (planner_full_node)
✅ DagPlanBuilderV2 降级为 planner_simple_node 的轻量Plan生成器 (2-3 Agent场景)
✅ Redis 配置热缓存全量生效
✅ asyncio.gather 并行构建GraphRegistry + Redis Pub/Sub
```

### Phase 3: 清理废弃 + Deep Agent落地（1周）

**目标**：删除废弃代码，实现deep_agent完整递归

```
改动清单:
✅ 删除 swarm_v20/route.py 中 route_node (被complexity_eval取代)
✅ 删除 swarm_v20/swarm.py 中 START→route 显式边 (route节点不再必要)
✅ DagPlanBuilderV2 wave分批逻辑保留但标记 deprecated, 下次迭代删除
✅ 实现 deep_agent = 递归调用 build_unified_orchestrator + thread_id隔离 (max_depth=3)
✅ 关闭32个特性开关中已迁移完成的开关:
  - swarm_v20_mode → deprecated (UnifiedOrchestrator内置等价能力)
  - enable_llm_native_planner → deprecated (planner_full_node已集成)
  - enable_plan_memory → 保留, 与 complexity_history 联动
  - enable_llm_replan → deprecated (reflect_node已集成)
✅ 更新文档注释, 统一对外只有一个入口
```

---

## 九、可观测性与熔断

### 9.1 OTel六层Span追踪

```
Span层级（从外到内）:
L1  unified_orchestrator.run         ← 整个请求
L2  complexity_eval                  ← LLM复杂度判定
L3  planner_simple / planner_full    ← Plan生成
L4  _execute_single_task             ← 单个Agent子任务
L5  agent_graph.invoke               ← BaseAgent内部图执行
L6  llm.call / tool.invoke           ← 最底层LLM和工具调用
```

每个Span携带的关键attributes：
```python
{
    "run_id": state.get("thread_id"),
    "query_hash": hashlib.md5(query.encode()).hexdigest(),
    "complexity_level": state.get("complexity_level"),
    "execution_mode": state.get("execution_mode"),
    "agent_slug": task["agent_slug"],
    "iteration": state.get("iteration"),
    "task_id": task["task_id"],
}
```

### 9.2 Agent粒度熔断

```python
# 在 _execute_single_task_node 执行前检查
async def _check_agent_circuit_breaker(agent_slug: str) -> bool:
    """返回True表示允许执行, False表示熔断"""
    cb = await get_redis()
    if cb is None:
        return True  # 无Redis时不熔断
    key = f"agentportcore:circuit_breaker:{agent_slug}"
    state = await cb.get(key)
    if state == b"open":
        logger.warning(f"[circuit_breaker] {agent_slug} is OPEN, skipping")
        return False
    return True

async def _record_agent_failure(agent_slug: str) -> None:
    cb = await get_redis()
    if cb is None:
        return
    key = f"agentportcore:circuit_breaker:{agent_slug}"
    # 简单熔断: 连续5次失败 → open, 30s后 half-open
    failures = await cb.incr(f"agentportcore:failure_count:{agent_slug}")
    await cb.expire(f"agentportcore:failure_count:{agent_slug}", 60)
    if failures >= 5:
        await cb.set(key, "open", ex=30)
        logger.warning(f"[circuit_breaker] {agent_slug} tripped OPEN after {failures} failures")

async def _record_agent_success(agent_slug: str) -> None:
    cb = await get_redis()
    if cb is None:
        return
    await cb.delete(f"agentportcore:failure_count:{agent_slug}")
    await cb.set(f"agentportcore:circuit_breaker:{agent_slug}", "closed")
```

---

## 十、复杂问题处理能力最终矩阵

| 复杂场景 | 处理路径 | 核心机制 |
|----------|----------|----------|
| 单Agent简单问答 | complexity_eval(L1) → direct_run | 跳过Plan直接调用 |
| 2-3 Agent串行协作 | complexity_eval(L2) → planner_simple → execute_waves | 简单Plan + 单次Send wave |
| 4-8 Agent并行+Wave依赖 | complexity_eval(L3) → planner_full → execute_loop + Send动态分发 | Pregel原生并行 + dependency过滤 |
| 条件分支路由 | planner生成conditions → _execute_single_task节点内 _eval_condition | LLM ConditionalEvaluator动态选择分支 |
| 超复杂10+Agent+动态重规划 | complexity_eval(L4) → planner_full → planner→execute→evaluate→reflect循环 | S1增量/S2中改/S3全量分级反思 |
| 深度嵌套子Agent | complexity_eval(needs_deep_search) → deep_dispatch → 递归build_unified_orchestrator | thread_id隔离 + max_depth=3 |
| 联邦远程Agent透明调度 | planner纳入federation_agents → _execute_single_task检查后build_federation_dispatch_node | 远程调用 + 超时熔断 |
| 失败自动恢复+增量修正 | _execute_single_task异常 → reflect_node → S1保留已成功task_results增量重规划 | LangGraph checkpoint自动恢复 |
| Plan基线复用 | complexity_eval → 相似query查complexity_history → planner_node baseline_adapt | PG向量相似度 + DagPlanBuilderV2.build_with_plan_memory |

---

## 十一、技术栈符合性检查

| 要求 | 状态 | 依据 |
|------|------|------|
| LangGraph官方优先 | ✅ | StateGraph + Send + PlanAndExecute范式 + AsyncPostgresSaver |
| PG统一存储 | ✅ | checkpoint + task_runs + complexity_history + parallel_groups_v20 |
| Redis可选缓存 | ✅ | 配置热缓存 + Blob二级缓存 + Pub/Sub失效 + 分布式锁 |
| 避免硬编码 | ✅ | 所有Agent列表/并行分组/复杂度判定 → PG表 + LLM动态 |
| 避免重复造轮子 | ✅ | 删除自研wave执行器、统一checkpoint初始化 |
| 2026技术栈前沿 | ✅ | LangGraph 1.x + psycopg3 + redis.asyncio + pydantic v2 |
| 稳定可上生产 | ✅ | OTel全链路 + 熔断 + checkpoint恢复 + 渐进式灰度 |
| 实用性优先 | ✅ | 三套体系收敛为一套，不引入新框架 |
| 允许大幅重构 | ✅ | 明确的Phase 1-3迁移路径，允许删除废弃代码 |

---

## 十二、风险与降级保护

| 风险 | 概率 | 影响 | 降级方案 |
|------|------|------|----------|
| LLM复杂度判定误判 | 中 | L1判成L3导致多花LLM token | 判定失败或confidence低时 → direct_run fallback |
| PlanAndExecute反思循环达到max_iterations | 低 | 用户等待时间过长 | evaluate_node强制score=3时退出循环返回当前结果 |
| Redis不可用 | 低 | 热更新不生效 + checkpoint Blob无缓存 | 所有Redis调用try/except降级为PG直查 |
| AsyncPostgresSaver连接池耗尽 | 低 | checkpoint写入失败 | MemorySaver fallback + 告警 |
| 深度嵌套超出max_depth | 低 | 资源爆炸 | deep_dispatch_node硬编码max_depth=3，超限强制END |
| 联邦Agent超时 | 中 | 单任务阻塞整个Plan | _execute_single_task内asyncio.wait_for(timeout) + 熔断 |

---

*实施周期: 3周 (Phase 1: 1周 / Phase 2: 2周 / Phase 3: 1周可与Phase 2后半段并行)*
*验收标准: 线上灰度阶段UnifiedOrchestrator处理≥70%流量，相同query的Plan质量不低于旧体系，OTel链路完整*