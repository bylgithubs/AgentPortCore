# AgentPortCore 2026 Q4 深层演进实施方案

> 定位：在 AgentPortCore 已完成 Phase 1-5 六大升级通道（复杂度 LLM 增强 / 运行时动态匹配 / 能力图谱 / 节点级分配 / Replanner 语义增强 / Plan 历史学习）基础上，推进 LLM 原生规划器、Plan 质量感知、条件分支 LLM 化、运行时动态加节点、元认知评估、跨引擎 Federation Plan 六大深层演进，对齐 2026 业界前沿（OpenAI o3/o4 Meta-Cognition / Google DeepAgents TaskRouter / Microsoft Agent Framework 0.5 Task Orchestrator / LangGraph create_react_agent / Coze Workflow 2.0）。
>
> 状态：✅ 方案已定稿，可立即实施。所有改动均为增量式，不破坏现有生产链路。
>
> 技术栈：后端 LangGraph + LangChain + DeepAgents Adapter；前端 TypeScript + Vue 3.4+ + Pinia + Vite 6+
>
> 文档边界：本方案覆盖 **Phase 1-5 已落开关的深化 + 新增 Phase 6-11 六大能力**。已完成的骨架-实例-运行三层、ExecutionMode 五模式、三大 Agent 协议（MCP/A2A/AG-UI）、三层六边形 DCHA 架构不在本文档范围——详见已落地方案。

---

## 零、前置与去重声明

### 0.1 已有方案覆盖矩阵

| 已有方案文档 | 覆盖范围 | 本文档边界 |
|-------------|---------|-----------|
| `20261030-多Agent动态编排与自主规划融合升级方案.md` | Phase 1 复杂度 LLM 增强 + Phase 2 节点级智能分配 + Phase 3 Replanner 语义增强 + Phase 4 能力图谱 + Phase 5 Plan 历史学习 | **深化** PlanMemory 质量感知排序（0.4 节）+ Conditional LLM 化（0.5 节）+ **新增** Phase 6-11 |
| `multi-agent-orchestration-upgrade-plan.md` | MetaRouter → DagPlan 通道打通 Phase 0-1 + 骨架兼容性过滤 | 不重复 |
| `fused-optimal-agent-architecture.md` | 骨架-实例-调度协作全链路 + ExecutionMode 融合 DAG + AAP SubagentRunService 隔离 | 不重复 |
| `agent-instance-selection-integration.md` | 前端实例下拉框 + 后端 Instance 层接入 Run 链路 | 不重复 |
| `scheme2-three-layer-hexagon-dynamic-core-domain.md` | 三层六边形 + 动态核心域 Port 组 + 9 条硬边界协议 | 不重复 |

### 0.2 Phase 编号对齐

| Phase | 对应 Settings 开关 | 已有状态 | 本文档动作 |
|-------|-------------------|---------|-----------|
| Phase 1 | `enable_llm_complexity` | 已实现，默认 False | 保持不变 |
| Phase 2 Layer B | `enable_instance_selector` | ✅ 默认 True | 保持不变 |
| Phase 2 Layer C | `enable_llm_node_desc`, `enable_llm_node_assign` | 已实现，默认 False | **深化**：Layer C 升级为 Layer D LLM 原生规划（P0-1，第 2 节） |
| Phase 3 | `enable_llm_replan` | 已实现，默认 False | **保持不变** |
| Phase 4 | `enable_runtime_registry` | 已实现，默认 False | **保持不变** |
| Phase 5 | `enable_plan_memory`, `pgvector_enabled` | 已实现，默认 False | **深化**：PlanMemory 质量感知排序（P0-2，第 3 节） |
| **Phase 6**（新） | `enable_llm_native_planner` | ✅ 已实现（2026-10-31） | ✅ 本文档新增（P0-1） |
| **Phase 7**（新） | `enable_llm_conditional` | ✅ 已实现（2026-10-31） | ✅ 本文档新增（P0-3） |
| **Phase 8**（新） | `enable_dynamic_node_append` | ✅ 已实现（2026-10-31） | ✅ 本文档新增（P1-2） |
| **Phase 9**（新） | `enable_meta_cognition` | ✅ 已实现（2026-10-31） | ✅ 本文档新增（P1-4） |
| **Phase 10**（新） | `enable_federated_plan_coordination` | ✅ 已实现（2026-10-31） | ✅ 本文档新增（P1-3） |
| **Phase 11**（新） | `skill_market_enabled`（已有）+ 自动发现 | 已有开关 | ✅ 本文档补充自动发现链路（P2-2） |

### 0.3 核心去重判定

| 候选能力 | 已有实现判定 | 结论 |
|---------|------------|------|
| PlanMemory 向量检索 | ✅ Phase 5 已实现 | 保留，新增质量感知排序层（叠加而非替代） |
| Replanner 四策略 S1-S4 | ✅ Phase 3 已实现 | 保留，新增 **S5 Expand** 策略（追加节点） |
| ExecutionMode FEDERATED | ✅ 已实现 FederationGateway + RemoteRegistry | 保留，新增 **跨引擎 Plan 协作层**（不是替代 RPC） |
| ConditionalExpressionEvaluator | ✅ 已实现简单表达式 | 保留，新增 **LLMConditionalEvaluator**（互补而非替代） |
| DagPlanBuilderV2 硬编码 L1-L4 形状 | ✅ 已实现 | **Phase 2 Layer C 之上叠加** Layer D LLM 原生规划，不替换 Layer A |

---

## 一、总体设计原则

### 1.1 后端 > 前端，整体性 > 局部性

- 后端每一项演进都先评估对现有 DCHA 架构（三层六边形 + 动态核心域 Port 组）的边界影响
- 前端只暴露后端已稳定输出的能力，不做后端尚未支撑的 UI 预测
- 每一项 Phase 新开关的默认值为 False，保证升级过程中生产链路零行为变化

### 1.2 统一技术栈

| 层 | 技术 | 版本要求 | 选型理由 |
|----|------|---------|---------|
| 规划 Agent | LangGraph `CompiledStateGraph` | ≥0.2.6 | DagNode 的 LangGraph 执行骨架已有基础，PlannerAgent 同骨架复用 |
| LLM Gateway | DeepAgents Adapter | 独立适配层 | `deepagents_adapter.py` 已有骨架，需补全 Router + Task 能力 |
| LLM 调用 | LangChain `ChatModel` | ≥0.3 | 已有 `llm_gateway/multi_model_router.py`，dashscope/deepseek/openai/ollama 四路 fallback |
| 向量检索 | pgvector | - | Phase 5 PlanMemory 已依赖，复用语义 |
| 任务状态机 | FastAPI SSE + 现有 EventBus | - | `agents/server.py` 已有 SSE 链路 |
| 前端 | TypeScript 5.5 + Vue 3.4 + Pinia 2.2 + Vite 6 | - | 类型安全、组合式 API 匹配 Agent 动态编排的响应式需求 |
| 前端 Agent 状态流 | native `EventSource` + composable | - | SSE 已有后端支撑，无需引入 WebSocket 复杂度 |

### 1.3 跨前后端接口版本化

新增 API 统一 `/api/v1.1/` 版本前缀（现有 `/api/v1/` 保持不变），Phase 6-11 的前端功能全部绑定新版本路由。

---

## 二、P0-1：Phase 6 LLM 原生规划器（核心增强） ✅ IMPLEMENTED

### 2.1 问题诊断：当前 Layer C 到底做了什么

当前 `DagPlanBuilderV2.build_with_modes()` 的调用链：

```python
# dag_plan_builder_v2.py:105-117
def build_with_modes(self, input_data, manifest_map=None):
    plan = self._legacy.build(input_data)           # ← Layer A: DagPlanBuilder 硬编码形状
    if manifest_map:
        self._mode_assigner.assign(plan.nodes, manifest_map)  # ← ExecutionMode 自动推荐
    self._auto_wire_io_mappings(plan)                # ← IO 自动连线
    return plan

# Phase 2 Layer C 的 LLM 增强路径（Settings.enable_llm_node_desc=True）:
# _enrich_node_descriptions_llm() → 在已有的 n1/n2/n3 节点上重写描述
# _assign_nodes_with_llm() → 在已有的 n1/n2/n3 节点上覆盖 agent_slug
```

**关键瓶颈：Layer A 是硬编码固定形状**。以 L3 为例，`build_plan_from_query()` 始终生成 `n1_analyze → n2_implement → n3_integrate` 三个固定节点。Layer C 的 LLM 只能 **改名/换 agent_slug**，**无法增删节点、无法改变拓扑（比如分叉并行）**。

对比业界 2026 主流：
- Google DeepAgents `TaskRouter`：LLM 从零分解 query → 生成 Task 树 → 动态路由
- OpenAI o3/o4 Meta-Cognition：LLM self-reflection → 调整中间计划
- LangGraph `create_react_agent` + 子图嵌套：支持 LLM 动态 invoke sub-graph
- Coze Workflow 2.0 "智能规划器"：LLM 输出 DSL → 前端可视化编辑 → 执行

**AgentPortCore 必须补上"LLM 从零生成 DAG"这条核心能力。**

### 2.2 架构设计：PlannerAgent 作为独立 LangGraph 骨架

#### 2.2.1 新增文件清单

```
engine/src/agentportcore/engine/agents/
├── planner_agent.py                          # ★ 新增 PlannerAgent 骨架
├── base.py                                   # 已有，不改

engine/src/agentportcore/engine/domain/dynamic/services/
├── llm_native_planner.py                     # ★ 新增 LLM 原生规划器服务
├── dag_plan_builder_v2.py                    # 已有，扩展 build_native_plan() 入口
├── llm_native_planner_prompts.py             # ★ 新增 Prompt 模板模块

contracts/ports.py                            # 新增 NativePlannerPort 协议
engine/src/agentportcore/engine/domain/dynamic/ports/
├── native_planner.py                         # ★ 新增 Port 实现
```

#### 2.2.2 NativePlannerPort 协议（contracts/ports.py 追加）

```python
# contracts/ports.py — 追加

@runtime_checkable
class NativePlannerPort(Protocol):
    """LLM 原生 DAG 规划器 Port.

    与 DagPlanBuilder（硬编码规则）形成互补:
    - DagPlanBuilder: 快速、确定性、零 token，适合 L1/L2
    - NativePlanner: 灵活、LLM 驱动、动态拓扑，适合 L3/L4 或规则误判场景
    """

    async def plan(
        self,
        *,
        user_query: str,
        complexity_level: str,
        manifest_map: dict[str, Any],
        max_nodes: int = 8,
        need_verification: bool = False,
    ) -> "PlannerOutput": ...

    async def refine_existing(
        self,
        *,
        existing_plan: "DagPlan",
        user_query: str,
        manifest_map: dict[str, Any],
        refinement_intent: str,
    ) -> "DagPlan": ...
```

#### 2.2.3 PlannerOutput 实体（domain/value_objects/planner.py 新增）

```python
# engine/src/agentportcore/engine/domain/value_objects/planner.py — 新增

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agentportcore.engine.domain.entities.dag import DagNode


@dataclass
class PlannerNode:
    """LLM 原始输出的节点描述——在转换为 DagNode 前的中间态."""
    node_id: str
    task_description: str
    suggested_agent_slug: str | None = None
    depends_on: list[str] = field(default_factory=list)
    branch_condition: str | None = None
    priority: int = 50
    execution_mode_hint: str | None = None


@dataclass
class PlannerOutput:
    """LLM 原生规划器的结构化输出."""
    nodes: list[PlannerNode]
    need_verification: bool
    reasoning: str
    fallback_used: bool = False
    fallback_reason: str | None = None

    def to_dag_nodes(
        self,
        manifest_map: dict[str, Any],
        default_mode: Any = None,
    ) -> list[DagNode]:
        """PlannerNode → DagNode 转换.

        职责:
        1. 校验 suggested_agent_slug 在 manifest_map 中存在
           不存在 → fallback 到 generic_pool（researcher/analyst/writer/coder）
        2. 分配 ExecutionMode（ExecutionModeAssigner 已有逻辑）
        3. 自动 fill node_id 为空字符串时的默认值
        4. 合法性校验失败的节点 → 丢弃（不崩溃）
        """
        ...
```

#### 2.2.4 PlannerAgent LangGraph 骨架（agents/planner_agent.py）

```python
# engine/src/agentportcore/engine/agents/planner_agent.py — 新增骨架

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from agentportcore.engine.agents.base import BaseAgent

if TYPE_CHECKING:
    from langgraph.graph import StateGraph, MessagesState


PLANNER_SYSTEM_PROMPT = """You are an expert DAG planner for multi-agent systems.

Your task: decompose complex user queries into a Directed Acyclic Graph (DAG) of agent tasks.

Hard constraints you MUST respect:
1. Topological order: depends_on MUST reference node_ids that exist and create no cycles
2. Agent assignment: suggested_agent_slug MUST match one of the available agents in the context
3. Node budget: total nodes MUST be <= {max_nodes}
4. Branch nodes: if you set branch_condition, you MUST also have corresponding branch targets

Output format: ONLY valid JSON — no markdown, no explanations outside the JSON structure.
"""


class PlannerAgent(BaseAgent):
    """LLM 原生 DAG 规划骨架.

    与 DagPlanBuilderV2 的关系:
    - L1/L2 或 enable_llm_native_planner=False → 走 DagPlanBuilderV2 硬编码路径（零 token）
    - L3/L4 且 enable_llm_native_planner=True → 走 PlannerAgent LLM 原生路径
    - PlannerAgent 失败时自动 fallback 到 DagPlanBuilderV2（fallback_used=True 标记）
    """

    context_schema_slug = "planner"
    default_config = {
        "system_prompt": PLANNER_SYSTEM_PROMPT,
        "model": "deepseek-v4-flash",
        "temperature": 0.1,
        "max_tokens": 4096,
        "supported_plan_levels": ["L3", "L4"],
        "can_orchestrate": True,
        "is_subagent_capable": False,
        "exposes_as_tool": False,
    }
    max_subagent_depth = 0
    expose_as_tool = False

    def _build_graph(self, ctx: dict[str, Any]) -> "StateGraph":
        from langgraph.graph import StateGraph, MessagesState

        sg = StateGraph(MessagesState)
        sg.add_node("plan_decompose", self._node_plan_decompose)
        sg.add_node("plan_validate", self._node_plan_validate)
        sg.set_entry_point("plan_decompose")
        sg.add_edge("plan_decompose", "plan_validate")
        sg.add_end_point("plan_validate")
        return sg

    async def _node_plan_decompose(self, state: dict[str, Any]) -> dict[str, Any]:
        """调用 LLM, 输出 JSON, 转换为 PlannerOutput."""
        ...

    async def _node_plan_validate(self, state: dict[str, Any]) -> dict[str, Any]:
        """拓扑校验 + agent_slug 合法性校验 + fallback 判定."""
        ...
```

#### 2.2.5 DagPlanBuilderV2 扩展：build_native_plan()

在现有 `build_with_modes()` / `build_with_plan_memory()` 基础上新增入口：

```python
# dag_plan_builder_v2.py — 新增 build_native_plan 入口

class DagPlanBuilderV2:

    async def build_native_plan(
        self,
        *,
        user_query: str,
        complexity_level: str,
        manifest_map: dict[str, Any],
        max_nodes: int | None = None,
        need_verification: bool | None = None,
    ) -> tuple["DagPlan", "PlannerOutput | None"]:
        """Phase 6: LLM 原生规划入口.

        调用链路:
        1. 检查 settings.enable_llm_native_planner
        2. 检查 complexity_level 是否在 ["L3", "L4"]
        3. 调用 NativePlannerPort.plan() → PlannerOutput
        4. PlannerOutput.to_dag_nodes(manifest_map) → list[DagNode]
        5. ExecutionModeAssigner.assign() 自动推荐模式
        6. _auto_wire_io_mappings() 自动连线
        7. 构造 DagPlan（附 reasoning / native_planner_used 标记）
        8. 若 LLM 失败 → fallback 到 build_with_modes()（native_planner_used=False）

        返回: (DagPlan, PlannerOutput | None)
        """
        ...
```

#### 2.2.6 拓扑校验与容错

`PlannerAgent._node_plan_validate()` 必须实现：

| 校验项 | 实现 | 失败行为 |
|--------|------|---------|
| 节点 ID 唯一性 | `len(ids) == len(set(ids))` | 标记 fallback |
| 无环拓扑 | Kahn's Algorithm 拓扑排序 | 标记 fallback |
| agent_slug 合法性 | `slug in manifest_map` 检查 | 自动替换为 generic_pool 兜底（保留节点，不丢弃） |
| depends_on 引用完整性 | 每个 dep 都在 nodes 中 | 截断为有效 dep |
| 节点数 ≤ max_nodes | 硬性限制 | 标记 fallback |
| JSON 可解析 | json.loads 包裹 | 自动重试 1 次 → 再失败则 fallback |

#### 2.2.7 Integration 接入点

**接入点 1：Run 创建链路（application/use_cases/dag_exec.py）**

```python
# dag_exec.py — DagExecUseCase.execute() 入口

# 伪代码：新增 build_strategy 决策
if complexity_level in ("L3", "L4") and settings.enable_llm_native_planner:
    dag_plan, planner_output = await dag_plan_builder.build_native_plan(...)
    if planner_output is not None:
        dag_plan.reasoning = planner_output.reasoning  # 新增字段
        dag_plan.native_planner_used = True             # 新增字段
else:
    dag_plan = dag_plan_builder.build_with_plan_memory(...)
```

**接入点 2：PlanMemory 存储（Phase 5 已实现）**

`plan_memory.store()` 自动附带 DagPlan 的 reasoning 和 planner_source（`"native_llm"` / `"legacy_builder"`），下次检索时 `quality_weight` 可根据 planner_source 做区分。

### 2.3 DagPlan 扩展字段

```python
# domain/entities/dag.py — DagPlan 实体追加字段

@dataclass
class DagPlan:
    # ... 已有字段保持不变 ...

    # ★ Phase 6 新增
    reasoning: str = ""
    native_planner_used: bool = False
    planner_source: str = "legacy_builder"   # "native_llm" | "legacy_builder" | "plan_memory_refined"
    refinement_count: int = 0                 # 被 refine 过的次数
```

### 2.4 前端适配（低侵入）

由于后端新增的是 **LLM 动态生成拓扑**，前端的展示组件 `DagCanvas.vue`（假设存在）需要处理：

| 场景 | 前端处理 |
|------|---------|
| `native_planner_used=True` | 在 DAG 画布标题旁显示 "AI 规划" 标记 + `reasoning` 展开面板 |
| `planner_source="legacy_builder"` | 不显示 AI 标记（现有行为保持不变） |
| PlannerAgent fallback | 后端自动标记 `fallback_used=True` → 前端显示 "LLM 规划降级为规则规划" 提示 |

前端新增 composable `usePlannerInfo()`，从 Run 详情接口读取 `planner_source` / `reasoning` / `refinement_count` 字段。

### 2.5 Settings 新开关

```python
# engine/config/settings.py — 追加

# ── Phase 6: LLM Native Planner ──────────────────────────
enable_llm_native_planner: bool = Field(
    default=False,
    description="Phase 6: 启用 LLM 原生 DAG 规划器 (PlannerAgent). 默认 False 保持 legacy DagPlanBuilder 路径.",
)
native_planner_model: str = Field(
    default="",
    description="Phase 6: PlannerAgent 使用的 LLM model. 为空则复用 default_llm_provider.",
)
native_planner_max_nodes: int = Field(
    default=8, ge=2, le=20,
    description="Phase 6: PlannerAgent 每次输出的最大节点数.",
)
native_planner_temperature: float = Field(
    default=0.1, ge=0.0, le=1.0,
    description="Phase 6: PlannerAgent LLM temperature (低温度确保确定性).",
)
native_planner_fallback_strict: bool = Field(
    default=True,
    description="Phase 6: PlannerAgent 拓扑校验失败时是否严格 fallback. False 则尽力修复.",
)
```

---

## 三、P0-2：Phase 5 深化 — PlanMemory 质量感知排序 ✅ IMPLEMENTED

### 3.1 问题诊断

Phase 5 `PlanMemory.find_similar()` 当前评分公式：

```python
# plan_memory.py: 简化当前实现
score = cosine_similarity(query_embedding, stored_embedding) * decay(age_hours)
return sorted_entries(score >= threshold)
```

但 `PlanMemoryEntry` 已有字段 **完全未被利用**：

| 字段 | 含义 | 当前状态 |
|------|------|---------|
| `success: bool` | 这次 Plan 执行是否最终成功 | ✅ 已集成 _score_with_quality() |
| `total_latency_ms: float` | 总耗时 | ✅ 已集成 _score_with_quality() |
| `feedback_score: float | None` | 用户评分 0-5 | ✅ 已集成 _score_with_quality() |
| `planner_source: str` | Phase 6 新增，标识是 legacy 还是 native_llm | — |

### 3.2 质量感知评分公式

```python
# plan_memory.py — 新增 _score_with_quality 方法

def _score_with_quality(
    self,
    *,
    cosine_sim: float,
    age_hours: float,
    entry: PlanMemoryEntry,
) -> float:
    similarity_decay = cosine_sim * self._time_decay(age_hours)

    quality_factor = 1.0
    if not entry.success:
        quality_factor *= 0.3
    if entry.feedback_score is not None:
        quality_factor += min(0.2, entry.feedback_score * 0.04)  # 5分 → +0.2
    if entry.total_latency_ms > 0:
        slow_penalty = min(0.15, entry.total_latency_ms / 60000)  # 60s → -0.1
        quality_factor -= slow_penalty
    if hasattr(entry, 'planner_source') and entry.planner_source == 'native_llm':
        quality_factor += 0.05

    return similarity_decay * max(0.1, quality_factor)
```

### 3.3 Plan Adaptation（Baseline Refinement）

当前 Phase 5 `build_with_plan_memory()` 找到 baseline 后直接沿用拓扑。新增 LLM 做 **adaptation** 而非 **copy**：

```python
# dag_plan_builder_v2.py — 扩展 _refine_from_baseline

async def _refine_from_baseline(
    self,
    *,
    baseline_plan: DagPlan,
    user_query: str,
    manifest_map: dict[str, Any],
    similarity_score: float,
) -> DagPlan:
    """Phase 5 深化: 找到相似历史 Plan 后, 用 LLM 做适配而非复制.

    当 similarity >= 0.7: 直接沿用（高相似度 → 低改动）
    当 0.4 <= similarity < 0.7: LLM 适配（调整节点描述、agent_slug、增删节点）
    当 similarity < 0.4: 不沿用, fallback 到 build_with_modes / Phase 6 native_planner
    """
    ...
```

适配 Prompt：

```
你是一个 Plan 适配器。下面是一条历史成功 Plan 和当前新 query。
请判断两者差异，输出调整后的 Plan（可能增删节点、修改 agent_slug、调整依赖）。

历史 query: {baseline.query}
历史 Plan 拓扑: {baseline_plan_as_json}
历史 Plan 执行结果: {baseline.success=}, {baseline.feedback_score=}, {baseline.total_latency_ms=}

当前 query: {new_query}
可用 Agents: {manifest_map_summary}

请输出调整后的 DagPlan JSON。要求:
- 保持拓扑合法性
- 如果历史 Plan 有失败节点, 删除或替换对应节点
- 如果用户反馈指出过特定节点不好, 优化那些节点
```

### 3.4 Settings 新开关

```python
# engine/config/settings.py — 追加

# ── Phase 5 Deepening: PlanMemory Quality & Adaptation ──
plan_memory_quality_weight_enabled: bool = Field(
    default=True,
    description="Phase 5 Deep: 启用 PlanMemory 质量感知排序（success/feedback/latency 加权）.",
)
plan_memory_adaptation_enabled: bool = Field(
    default=False,
    description="Phase 5 Deep: 启用 LLM Plan Adaptation（找到 baseline 后 LLM 适配而非复制）.",
)
plan_memory_adaptation_similarity_threshold: float = Field(
    default=0.4, ge=0.0, le=1.0,
    description="Phase 5 Deep: 相似度低于此值时不沿用 baseline, 走独立规划路径.",
)
```

---

## 四、P0-3：Phase 7 Conditional 条件引擎 LLM 化 ✅ IMPLEMENTED

### 4.1 问题诊断

当前 `ConditionalExpressionEvaluator` 支持的表达式语法：

```python
# 当前能处理
"${node_id}.status == 'completed'"
"${node_id}.output.confidence > 0.8"
"${n1}.status == 'completed' && ${n2}.status != 'failed'"
```

**无法处理的场景：**
- "如果前序节点 A 产出的质量很差（需要理解自然语言判断）" → 无法用表达式写
- "根据 Research 的结论决定走 DeepDive 还是 QuickSummary 分支" → Research 结论是长文本，表达式引擎无法理解内容
- "如果代码 Review 的问题严重度 >= Critical 则走重写分支" → 严重度是 LLM 生成的字符串，表达式无法分级

### 4.2 LLMConditionalEvaluator 设计

#### 4.2.1 新文件

```
engine/src/agentportcore/engine/domain/dynamic/services/
├── llm_conditional_evaluator.py   # ★ 新增
```

#### 4.2.2 接口定义

```python
# contracts/ports.py 或 domain/dynamic/ports/ 追加

@runtime_checkable
class ConditionalEvaluatorPort(Protocol):
    """条件求值 Port — 支持表达式和 LLM 双轨."""

    async def evaluate(
        self,
        *,
        condition_expr: str | None = None,
        llm_condition: "LLMCondition | None" = None,
        node_outputs: dict[str, Any],
        default_branch: str | None = None,
    ) -> "ConditionalResult": ...


@dataclass
class LLMCondition:
    """LLM 条件分支定义."""
    prompt_template: str                              # 含 {output_refs} 占位符
    branches: list["LLMBranch"]                       # 候选分支
    confidence_threshold: float = 0.5


@dataclass
class LLMBranch:
    label: str                                        # 分支标签（如 "deep_dive", "quick_summary"）
    target_node_id: str                               # 分支命中时路由到的节点
    description: str                                  # 给 LLM 的选择提示


@dataclass
class ConditionalResult:
    chosen_label: str                                 # 选中的分支 label
    target_node_id: str                               # 路由目标节点
    confidence: float                                 # LLM 置信度（表达式模式固定 1.0）
    reasoning: str = ""                               # LLM 的选择理由
    evaluator_used: str = "expression" | "llm"
```

#### 4.2.3 DagNode 扩展字段

```python
# domain/entities/dag.py — DagNode 追加（兼容已有 branches dict）

@dataclass
class DagNode:
    # ... 已有字段 ...

    # ★ Phase 7 新增
    llm_condition_prompt: str | None = None            # LLM 条件分支 prompt 模板
    llm_branches: list[dict[str, Any]] | None = None   # [{"label": "...", "target": "...", "desc": "..."}]
    llm_condition_confidence_threshold: float = 0.5
    condition_fallback_branch: str | None = None       # LLM 置信度不足时的默认分支
```

#### 4.2.4 LLM 条件求值 Prompt

```
你是多Agent DAG的条件路由决策器。

前序节点产出摘要:
{node_outputs_summary}

请判断: 在以下分支中选择最适合的一个继续执行。

候选分支:
{branches_formatted}

决策标准: {llm_condition_prompt}

输出: 仅返回 JSON
{{"chosen_label": "...", "confidence": 0.0-1.0, "reasoning": "<一句话>"}}
```

#### 4.2.5 DagExecutorV2 路由集成

```python
# dag_exec_v2.py — 扩展 CONDITIONAL 模式的处理逻辑

# 原逻辑: 调用 ConditionalExpressionEvaluator.eval(condition_expr, node_outputs)
# 新增分支: 如果 dag_node.llm_condition_prompt 不为 None
#   → 优先调用 LLMConditionalEvaluator.evaluate()
#   → 置信度 < confidence_threshold → fallback 到 condition_fallback_branch
#   → condition_fallback_branch 也为空 → fallback 到 expression 模式（如果 condition_expr 也存在）
#   → 全部失败 → S3 Skip 该节点，继续下一 wave
```

### 4.3 PlannerAgent 自动生成 LLM 条件

Phase 6 PlannerAgent 在输出 DAG 时，如果检测到分支可能性，可以自动填充 `llm_condition_prompt` 和 `llm_branches`。Prompt 中新增：

```
You may optionally add conditional branching. To create a conditional node:
- Set execution_mode_hint = "CONDITIONAL"
- Set branch_condition = "<natural language decision prompt>"
- List 2-3 possible branches with their target node_ids

Example conditional JSON:
{{
  "node_id": "n4_decision",
  "task_description": "Decide whether to deep-dive or summarize",
  "execution_mode_hint": "CONDITIONAL",
  "llm_condition_prompt": "Based on research findings, determine if we need a deep dive or can summarize",
  "llm_branches": [
    {{"label": "deep_dive", "target_node_id": "n5_deep_research", "desc": "Findings need more detail"}},
    {{"label": "summarize", "target_node_id": "n5_summary", "desc": "Findings are sufficient"}}
  ]
}}
```

### 4.4 Settings 新开关

```python
# engine/config/settings.py — 追加

# ── Phase 7: LLM Conditional Branching ──
enable_llm_conditional: bool = Field(
    default=False,
    description="Phase 7: 启用 LLM 条件分支求值器 (LLMConditionalEvaluator).",
)
llm_conditional_model: str = Field(
    default="",
    description="Phase 7: LLMConditionalEvaluator 使用的 model. 为空则复用 default_llm_provider.",
)
llm_conditional_confidence_threshold: float = Field(
    default=0.5, ge=0.0, le=1.0,
    description="Phase 7: LLM 条件分支的最低置信度阈值. 低于此值走 fallback.",
)
```

---

## 五、P1-2：Phase 8 运行时动态加节点（Replanner S5 Expand） ✅ IMPLEMENTED

### 5.1 问题诊断

当前 DAG 生命周期：`build → waves 拓扑排序 → execute → end/replan`。DAG 一旦构建，**wave 之间不可追加新节点**。

但实际运行中常见场景：
- Wave 1 Research 产出发现需要补充某个方向的信息 → 应该追加一个子 Research 节点
- Wave 2 Implement 实现到一半发现缺少某个前置步骤 → 应该在当前 wave 之前插入新节点
- Replanner S2 Switch Agent 时发现新的 Agent 有独特能力 → 应该追加一个利用该能力的新节点

对比 2026 主流：
- OpenAI Swarm：动态 handoff 可以 **任意** 切换到另一个 Agent（等价于动态插入节点）
- DeepAgents TaskRouter：运行时可以 delegate 新 Task → 动态添加
- LangGraph：支持 `Command(goto="...")` 在运行时跳转子图

### 5.2 Replanner S5 Expand 策略

#### 5.2.1 新文件

```
engine/src/agentportcore/engine/domain/dynamic/services/
├── replanner.py                        # 已有，追加 S5 策略
├── dynamic_node_manager.py             # ★ 新增：DAG 运行时节点管理器
```

#### 5.2.2 DynamicNodeManager

```python
# dynamic_node_manager.py — 新增

class DynamicNodeManager:
    """DagPlan 运行时动态节点增删管理器.

    被 DagExecutorV2 和 Replanner 同时消费.
    """

    async def append_node(
        self,
        *,
        session: "DagSession",
        node: "DagNode",
        insert_after_wave: int | None = None,
        rerun_topology: bool = True,
    ) -> "DagPlan":
        """追加一个新节点到 DAG.

        行为:
        1. 在 dag_plan.nodes 中追加节点
        2. 重新拓扑排序 → 重新分 wave
        3. 标记 rerun_topology=True 时，session 已完成的 wave 不受影响，
           未执行的 waves 按新拓扑重新调度
        4. Blackboard 同步新增节点的依赖快照
        """
        ...

    async def remove_node(
        self,
        *,
        session: "DagSession",
        node_id: str,
        rerun_topology: bool = True,
    ) -> "DagPlan":
        """移除一个节点（必须 status in pending/skipped/failed）.

        如果有下游节点 depends_on 此节点:
        - 尝试自动将下游节点的 depends_on 指向其他已完成的邻居（启发式）
        - 无法自动修复则标记下游节点为 skipped
        """
        ...

    async def insert_before(
        self,
        *,
        session: "DagSession",
        node: "DagNode",
        before_node_id: str,
        rerun_topology: bool = True,
    ) -> "DagPlan":
        """在指定节点之前插入新节点.

        行为:
        1. 新节点的 depends_on = before_node_id 原有 depends_on
        2. before_node_id.depends_on 追加新节点 ID
        3. 重新拓扑排序
        """
        ...
```

#### 5.2.3 Replanner S5 Expand

在现有 S1-S4 基础上追加 S5：

```python
# replanner.py — select_strategy() 追加 S5 判定

# 新增 LLM 选择 S5 的 Prompt（ENABLE_LLM_REPLAN=True 时触发）
EXPAND_PROMPT = """前序 wave 执行中发现了一个新需求，可以追加新节点来处理.

已完成的节点输出摘要: {completed_summaries}
失败节点: {failed_nodes}
可用 Agents: {agent_pool}

建议是否追加节点 (S5)，或走其他策略 (S1/S2/S3/S4)。
如果选 S5，请输出追加节点的建议。"""

S5_FIXED_NODE_POOL = {
    "deep_research":  {"agent_slug": "researcher", "task": "Deep dive research", "depends_on": ["research_node_id"]},
    "quick_verify":   {"agent_slug": "critic",      "task": "Quick verification",    "depends_on": ["output_node_id"]},
    "add_step":       {"agent_slug": "primary",      "task": "Missing step",         "depends_on": ["blocked_node_id"]},
}
```

`Replanner.replan()` 的 S5 分支：

```python
async def _strategy_s5_expand(self, session, failed_node, suggestion):
    # 1. suggestion 可以来自 LLM 或启发式（EXPAND_PROMPT）
    # 2. 构造新的 DagNode
    # 3. 调用 dynamic_node_manager.append_node()
    # 4. session.replan_count += 1
    # 5. 返回调整后的 DagPlan + status="expanded"
```

#### 5.2.4 DagExecutorV2 集成

在 `execute_wave()` 的每个 wave 结束后增加 **post-wave hook**：

```python
# dag_exec_v2.py — execute_wave() 返回后追加

if settings.enable_dynamic_node_append:
    should_expand = await self._check_wave_expansion_opportunity(session, wave_results)
    if should_expand:
        expanded_plan = await self._dynamic_node_manager._strategy_s5_expand(...)
        session.dag_plan = expanded_plan
        # 不增加 replan_count —— expansion 不是错误恢复，是能力增强
```

### 5.3 Settings 新开关

```python
# engine/config/settings.py — 追加

# ── Phase 8: Runtime Dynamic Node Append (Replanner S5) ──
enable_dynamic_node_append: bool = Field(
    default=False,
    description="Phase 8: 启用运行时节点动态增删能力 (Replanner S5 + DynamicNodeManager).",
)
s5_expand_llm_enabled: bool = Field(
    default=False,
    description="Phase 8: S5 Expand 策略启用 LLM 辅助判定.",
)
s5_expand_max_nodes_per_run: int = Field(
    default=3, ge=1, le=10,
    description="Phase 8: 单次 Run 最多允许 S5 追加的节点数上限.",
)
```

---

## 六、P1-4：Phase 9 执行过程元认知评估（Meta-Cognition） ✅ IMPLEMENTED

### 6.1 设计思路

借鉴 OpenAI o3/o4 的 self-reflection 思想：**在 DAG 每个 wave 执行后，让 LLM 做一次轻量级元认知评估**，判断是否需要调整执行策略。

与 S5 Expand 的区别：
- S5 是 **具体的节点增删操作**
- Meta-Cognition 是 **宏观的策略评估** —— 可能触发 S1-S5 中任意一个，或选择继续、或选择提前结束

### 6.2 MetaCognitionService

#### 6.2.1 新文件

```
engine/src/agentportcore/engine/domain/dynamic/services/
├── meta_cognition.py                   # ★ 新增
```

#### 6.2.2 接口

```python
@dataclass
class MetaCognitionResult:
    decision: Literal["continue", "replan", "expand", "finish_early", "request_hitl"]
    target_strategy: str | None = None       # decision="replan" 时 S1-S4
    reasoning: str = ""
    confidence: float = 0.0
    wave_index: int = 0


class MetaCognitionService:

    async def evaluate(
        self,
        *,
        session: "DagSession",
        wave_results: list[Any],
        blackboard_summary: dict[str, Any],
        user_query: str,
    ) -> MetaCognitionResult:
        """在每个 wave 执行后调用.

        LLM 看到的上下文:
        - 原始用户 query
        - 已完成节点的 output 摘要（不是完整内容，避免 token 爆炸）
        - 失败节点 + 错误摘要
        - Blackboard 关键键值对
        - 剩余待执行节点列表（精简版）

        轻量级: 约 500-800 tokens，temperature=0.1，约 1-2s latency.
        """
        ...
```

#### 6.2.3 Prompt

```
你是多Agent DAG 编排的元认知评估器。

原始用户 query: {query}

当前 DAG 执行状态:
- 已完成 {completed_count} 个节点: {completed_ids}
- 失败 {failed_count} 个节点: {failed_ids_with_error_summary}
- Blackboard 摘要: {bb_key_summary}
- 剩余 {pending_count} 个待执行节点: {pending_ids}

请评估:
A) 继续执行剩余节点
B) 触发 Replanner (指定 S1-S4 中哪一个策略, 及目标节点)
C) 追加新节点 (S5 Expand)
D) 提前结束: 当前产出已足够回答用户 query, 跳过剩余节点
E) 请求人工介入 (风险过高)

输出: 仅 JSON
{{"decision": "A|B|C|D|E", "target_strategy": "S1|...|null", "reasoning": "<一句话>", "confidence": 0.0-1.0}}
```

#### 6.2.4 DagExecutorV2 集成

```python
# dag_exec_v2.py — execute_wave() 完成后追加

if settings.enable_meta_cognition:
    meta_result = await self._meta_cognition.evaluate(session, wave_results, bb_summary, query)
    match meta_result.decision:
        case "continue":
            pass  # 正常进入下一 wave
        case "replan":
            session.last_meta_cognition = meta_result
            return DagExecutorControlFlow.REPLAN
        case "expand":
            # 调用 dynamic_node_manager.append_node() —— 但节点建议来自 meta_result
            ...
        case "finish_early":
            session.early_finish_reason = meta_result.reasoning
            return DagExecutorControlFlow.FINISH_EARLY
        case "request_hitl":
            ...  # 走 governance HITL 已有链路
```

#### 6.2.5 性能控制

| 控制项 | 配置 | 默认值 |
|--------|------|--------|
| 每个 Run 最多调用次数 | `meta_cognition_max_calls_per_run` | min(10, total_waves) |
| 节点 output 截断长度 | `meta_cognition_output_max_chars` | 500 chars/node |
| 间隔 wave 才调用 | `meta_cognition_interval_waves` | 2（每 2 个 wave 调一次，减少开销） |
| 跳过条件 | 连续 3 个 wave 全部成功无失败 | 自动跳过 |

### 6.3 Settings 新开关

```python
# engine/config/settings.py — 追加

# ── Phase 9: Meta-Cognition Wave Evaluation ──
enable_meta_cognition: bool = Field(
    default=False,
    description="Phase 9: 启用 DAG 执行过程中的 LLM 元认知评估.",
)
meta_cognition_interval_waves: int = Field(
    default=2, ge=1, le=10,
    description="Phase 9: 每执行 N 个 wave 调用一次 MetaCognition.",
)
meta_cognition_max_calls_per_run: int = Field(
    default=10, ge=1, le=30,
    description="Phase 9: 单次 Run 最多 Meta-Cognition 调用次数.",
)
meta_cognition_output_max_chars: int = Field(
    default=500, ge=50, le=5000,
    description="Phase 9: Meta-Cognition 每个节点 output 截断字符数.",
)
```

---

## 七、P1-3：Phase 10 Federation 跨引擎 Plan 协作 ✅ IMPLEMENTED

### 7.1 问题诊断

当前 Federation 只做了 **RPC 调用**：`FederationRouter.route_node()` → 远端 Agent 执行 → 返回结果。DAG 的规划权完全在本地 Engine。

真正的 Federation Plan 应该是：
- Engine A 规划时把 Engine B 的 Agent 当作候选池的一部分
- DAG 中某些节点路由到 Engine B 执行
- 执行结果自动同步回 Engine A 的 Blackboard
- Engine A 继续编排后续节点

### 7.2 架构设计

#### 7.2.1 数据流

```
Engine A (Planner)                     Engine B (Executor)
    │                                      │
    │  1. Planner 在 manifest_map 中        │
    │     包含 FederationRegistry          │
    │     发现的远端 Agent                  │
    │                                      │
    │  2. DagPlanBuilder → DagNode         │
    │     {execution_mode: FEDERATED,       │
    │      routing_metadata: {engine_id: B}}│
    │                                      │
    │  3. DagExecutorV2 FEDERATED 路由     │
    │ ──── FederationRouter.invoke() ────▶│
    │     (HMAC-SHA256 签名)               │  4. Engine B Agent 执行
    │                                      │     独立 Sandbox
    │  5. 结果返回 + BB 同步 ◀────────────│
    │     isolate_import(snapshot)          │
    │                                      │
    │  6. 继续后续 wave                    │
```

#### 7.2.2 PlannerAgent 感知远端 Agent

```python
# llm_native_planner.py — manifest_map 组装时追加

async def _build_manifest_map_with_federation(self) -> dict[str, AgentManifest]:
    manifest_map = await self._local_registry.get_all_manifests()

    if settings.enable_federated_plan_coordination and settings.federation_enabled:
        remote_agents = self._federation_gateway.list_agents(available_only=True)
        for remote in remote_agents:
            # 远端 Agent 包装为 AgentManifest 的 remote 变体
            manifest_map[f"remote:{remote.agent_id}"] = AgentManifest(
                slug=f"remote:{remote.agent_id}",
                name=remote.name,
                capabilities=remote.capabilities,
                is_remote=True,
                remote_engine_id=remote.engine_id,
                remote_endpoint=remote.endpoint,
            )

    return manifest_map
```

#### 7.2.3 DagNode.routing_metadata

```python
# domain/entities/dag.py — DagNode 追加

@dataclass
class DagNode:
    # ... 已有 ...

    # ★ Phase 10 新增
    routing_metadata: dict[str, Any] | None = None
    # 当 execution_mode = FEDERATED 时:
    # {
    #   "target_engine_id": "engine-b",
    #   "target_endpoint": "https://engine-b.example.com",
    #   "remote_agent_id": "census-researcher",
    #   "timeout_ms": 60000,
    #   "circuit_breaker_ref": "federation_engine_b",
    # }
```

#### 7.2.4 Federation Invoke 增强

```python
# infrastructure/federation/gateway.py — invoke() 追加

async def invoke(self, agent_id: str, query: str, *,
                 messages: list[dict[str, Any]] | None = None,
                 context: dict[str, Any] | None = None,
                 dag_provenance: dict[str, Any] | None = None,  # ★ 新增
                 timeout_ms: int = 60_000) -> dict[str, Any]:
    """执行跨引擎 Agent 调用.

    dag_provenance: 传入后, 远端 Engine 会将执行记录归因到发起端的 DagRun.
    """
    ...
    # 签名头中注入 X-DAG-Thread-Id 和 X-Correlation-Id
    # 远端返回后, 自动合并 Blackboard 快照
```

#### 7.2.5 Circuit Breaker 保护

```python
# FederationRouter.route_node() 追加

# 每个 remote engine_id 持有独立的 CircuitBreakerStore（复用 Knowledge 已有实现）
# 熔断后自动将该 Engine 的所有 Agent 从 manifest_map 中移除 → Planner 不再分配
# Replanner S2 Switch Agent 可以切换到本地等价 Agent 或其他 Engine
```

### 7.3 Settings 新开关

```python
# engine/config/settings.py — 追加

# ── Phase 10: Federated Plan Coordination ──
enable_federated_plan_coordination: bool = Field(
    default=False,
    description="Phase 10: 启用 Planner 将远端 Federation Agent 纳入候选池.",
)
federation_blackboard_sync_enabled: bool = Field(
    default=True,
    description="Phase 10: Federation 调用后自动同步远端 Blackboard 快照回本地.",
)
federation_circuit_breaker_enabled: bool = Field(
    default=True,
    description="Phase 10: 每个远端 Engine 独立 Circuit Breaker 保护.",
)
```

---

## 八、P2-1：从 DAG 到 Causal Graph（长期演进） ⏳ FUTURE

### 8.1 设计思路

DAG 的拓扑约束是 `depends_on` —— 父节点全部完成后子节点才开始。但复杂场景需要：
- **条件触发边**：`depends_on = [("n1", "verified")]` —— n1 完成但需要达到某个状态
- **反馈环**：Critic Agent 评审 → Researcher Agent 根据评审意见修改 → 循环直到收敛
- **消息传递边**：Agent A 产出后立即通知 Agent B（不等 wave 调度）

### 8.2 CausalGraph 实体草案

```python
# domain/entities/causal.py — 未来新增（不在本实施方案范围，仅预留）

@dataclass
class CausalEdge:
    source_id: str
    target_id: str
    trigger: Literal["on_complete", "on_condition", "on_message"]
    condition_expr: str | None = None
    max_iterations: int = 1  # 反馈环时设置

@dataclass
class CausalGraph:
    nodes: list[DagNode]
    edges: list[CausalEdge]
    # CausalGraph 向下兼容 DagPlan：
    # - 当所有 edge.trigger="on_complete" 且无环时 → 退化为 DAG
    # - DagExecutorV2 可通过 adapter 消费 CausalGraph
```

### 8.3 演进路径

1. **Phase 10.5**：DagNode.depends_on 支持 tuple 形式 `"n1"` → `("n1", "completed")` / `("n1", "verified")`
2. **Phase 11**：支持 max_iterations > 1 的反馈环
3. **Phase 12**：支持 on_message 触发（Blackboard Pub/Sub）

---

## 九、工程健壮性修复 ✅ E1/E2/E3/E4/E5 DONE

### 9.1 DagExecutorV2 Node 级 Error Boundary

当前 DagExecutorV2 虽然有 Replanner 兜底，但 node 执行层没有独立的 error boundary。如果某个 node 的 LangGraph 执行抛异常，可能连带影响同 wave 的其他 node（取决于并发模型）。

**修复方案**：在 DagExecutorV2 的 `_run_node()` 方法中包裹独立 try/except：

```python
# dag_exec_v2.py — _run_node() 修复

async def _run_node(self, node: DagNode, session: DagSession) -> None:
    try:
        # 执行逻辑（已有）
        ...
    except Exception as exc:
        logger.exception(f"DagNode {node.node_id} failed", exc)
        node.status = DagNodeStatus.FAILED
        node.error_message = str(exc)

        # ★ 新增: 自动触发 Replanner（之前是由 wave 完成后统一检查）
        if self._replanner is not None and session.replan_count < MAX_REPLANS:
            replan_result = await self._replanner.replan(
                session, node, suggestion=None
            )
            if replan_result.action == "retry_same":
                return await self._run_node(replan_result.retry_node, session)
            elif replan_result.action == "switch_agent":
                return await self._run_node(replan_result.new_node, session)
            elif replan_result.action == "skip":
                node.status = DagNodeStatus.SKIPPED
                return
        # 超出 replan 限制 → 保持 FAILED
```

### 9.2 Replanner 与 Checkpoint 联动

当前 Replanner S4 Rewrite 会丢弃失败子图的存活节点状态，但没有在重写前自动保存 checkpoint。

**修复方案**：

```python
# replanner.py — _strategy_s4_rewrite 前置

async def _strategy_s4_rewrite(self, session, failed_node):
    # ★ 新增: S4 触发前自动 snapshot
    if settings.checkpoint_enabled:
        await self._checkpoint_store.save(
            dag_thread_id=session.dag_thread_id,
            checkpoint_tag="pre_replan_s4",
            dag_plan_snapshot=session.dag_plan,
        )

    # 后续 LLM 重写逻辑（已有）
    ...
```

### 9.3 Federation Rate Limiting

当前 Federation 网关没有流量控制。

**修复方案**：

```python
# FederationRouter.route_node()

# 复用 Knowledge 已有的 CircuitBreakerStore + Token Bucket
async def route_node(self, node: DagNode, session: DagSession):
    metadata = node.routing_metadata or {}
    engine_id = metadata.get("target_engine_id", "unknown")

    if not self._circuit_breaker.allow_request(engine_id):
        raise FederationCircuitOpenError(engine_id)

    # Token Bucket per engine
    allowed = self._rate_limiter.consume(engine_id, tokens=1)
    if not allowed:
        raise FederationRateLimitError(engine_id)

    # 调用逻辑（已有）
    ...
```

### 9.4 PlanMemory Embedding 维度对齐

当前 PlanMemory 硬编码 embedding_dim=384（`_embed_cache`）。Settings 中已有 `knowledge_pg_embedding_dim: int = 384` 和 `embeddings_adapter`。

**修复**：PlanMemory 直接复用 `settings.knowledge_pg_embedding_dim`，去掉硬编码。

### 9.5 SubagentExecutor 幂等验证集成

当前 SubagentExecutor 有完整的幂等机制（`compute_child_thread_id` + `compute_request_id` + `BUSY_TTL_SECONDS` + `_idempotent_cache`），但 DagExecutorV2 的 ISOLATED 模式没有真正用上。

**修复**：

```python
# dag_exec_v2.py — ISOLATED 模式调用 SubagentExecutor 时

child_thread_id = SubagentExecutor.compute_child_thread_id(
    parent_thread_id=session.dag_thread_id,
    node_id=node.node_id,
    tool_call_id=str(time.time_ns()),
)

# 检查是否有可复用结果
cached = self._subagent_executor._idempotent_cache.get(child_thread_id)
if cached is not None and cached.succeeded:
    node.output = cached.output
    node.status = DagNodeStatus.COMPLETED
    return cached

# 正常执行
result = await self._subagent_executor.execute(node, child_thread_id)
```

### 9.6 Settings 变更审计端点

```python
# server/routers/ 新增 settings.py

@router.get("/api/v1.1/settings/diff")
async def get_settings_diff():
    """列出当前 Settings 中非默认值的开关 + 影响分析."""
    default_settings = Settings()
    current_settings = get_settings()

    diffs = []
    for field_name in Settings.model_fields:
        default_val = getattr(default_settings, field_name)
        current_val = getattr(current_settings, field_name)
        if current_val != default_val:
            diffs.append({
                "field": field_name,
                "default": str(default_val),
                "current": str(current_val),
                "phase": _detect_phase(field_name),
                "description": Settings.model_fields[field_name].description,
            })

    # 按 Phase 分组
    return {"diffs": diffs, "grouped_by_phase": ...}
```

### 9.7 错误修复清单

| # | 文件 | 问题 | 修复 |
|---|------|------|------|
| E1 | `dag_exec_v2.py:_ensure_metrics()` | `_METRICS` 类变量在 `reset_metrics()` 设为 None 后，`get_metrics()` 和 `_ensure_metrics()` 有 race condition | 把 `_METRICS` 从 `None` 哨兵改为 `{}` 默认值，reset 改为清空字典 |
| E2 | `replanner.py` S2 fallback | `generic_pool` 的 fallback 候选（researcher_agent/analyst_agent 等）是硬编码字符串，如果对应的骨架未注册会失败 | S2 先从 `AgentRegistry.get_all_slugs()` 动态获取，找不到再 fallback generic_pool |
| E3 | `plan_memory.py` in-memory cosine | `_cosine_similarity` 当两个向量其中一个全零时会返回 NaN | 加 `if all(v == 0 for v in a) or all(v == 0 for v in b): return 0.0` |
| E4 | `dag_persistence.py` restore | `restore_from_db()` 恢复后 `session.dag_plan.node_map` 的节点 status 可能与 DB 不一致（进程 crash 时状态半写入） | restore 时增加 **一致性校验**：已完成 wave 的节点 status 必须全 COMPLETED，否则标记为 replan |
| E5 | `complexity_estimator.py` default L2 | 无关键词匹配时默认 L2，但空 query 已特殊处理返回 L1 | 空 query 之外的无匹配场景，加 query 长度判断：短 (<20字) → L1 |

---

## 十、前端演进（TypeScript + Vue 3） ✅ COMPONENTS + COMPOSABLES

### 10.1 架构总览

```
frontend/
├── src/
│   ├── composables/
│   │   ├── usePlannerInfo.ts       # ★ Phase 6: planner_source / reasoning 消费
│   │   ├── useDagCanvas.ts         # DAG 画布状态管理（扩展条件分支渲染）
│   │   ├── usePlanMemoryHistory.ts # Phase 5 深化: 历史 Plan 质量指标展示
│   │   ├── useDynamicNodeState.ts  # ★ Phase 8: 运行时动态节点增删响应式
│   │   └── useMetaCognitionEvents.ts # ★ Phase 9: Meta-Cognition SSE 事件
│   ├── stores/
│   │   └── run-detail.ts           # 扩展: planner_info / meta_cognition_log
│   ├── components/
│   │   ├── dag/
│   │   │   ├── DagCanvas.vue       # 扩展: 条件分支边 + 反馈环虚线 + 动态节点 badge
│   │   │   ├── DagNodeCard.vue     # 扩展: remote engine 标记 + replan_count badge
│   │   │   └── ConditionLabel.vue  # ★ Phase 7: 条件分支类型 badge (expression / llm)
│   │   ├── planner/
│   │   │   ├── PlannerReasoning.vue    # ★ Phase 6: LLM 规划 reasoning 展开
│   │   │   ├── PlannerSourceBadge.vue  # ★ Phase 6: AI 规划 / 规则规划标记
│   │   │   └── PlannerAdaptationLog.vue # ★ Phase 5 Deep: Plan Adaptation 变更对比
│   │   ├── meta/
│   │   │   ├── MetaCognitionPanel.vue  # ★ Phase 9: 元认知评估 timeline
│   │   │   └── MetaDecisionBadge.vue    # ★ Phase 9: continue/replan/expand/finish_early 标记
│   │   └── federation/
│   │       └── RemoteEngineTag.vue      # ★ Phase 10: 远端 Engine 节点标记
│   ├── types/
│   │   ├── dag.ts                  # 扩展 PlannerNode / PlannerOutput / LLMCondition
│   │   └── plan.ts                 # 扩展 DagPlan.reasoning / planner_source
│   └── api/
│       └── dag.ts                  # 新增 /v1.1/ 版本路由
```

### 10.2 关键 TypeScript 类型定义

```typescript
// src/types/dag.ts — 新增

export interface PlannerNode {
  node_id: string
  task_description: string
  suggested_agent_slug?: string
  depends_on: string[]
  branch_condition?: string
  priority: number
  execution_mode_hint?: string
}

export interface PlannerOutput {
  nodes: PlannerNode[]
  need_verification: boolean
  reasoning: string
  fallback_used: boolean
  fallback_reason?: string
}

export interface LLMCondition {
  prompt_template: string
  branches: LLMBranch[]
  confidence_threshold: number
}

export interface LLMBranch {
  label: string
  target_node_id: string
  description: string
}

export interface MetaCognitionResult {
  decision: "continue" | "replan" | "expand" | "finish_early" | "request_hitl"
  target_strategy?: "S1" | "S2" | "S3" | "S4" | "S5"
  reasoning: string
  confidence: number
  wave_index: number
}

export interface DagPlan {
  // ... 已有字段 ...
  reasoning?: string               // Phase 6
  native_planner_used?: boolean    // Phase 6
  planner_source?: "native_llm" | "legacy_builder" | "plan_memory_refined"
  refinement_count?: number       // Phase 5 Deep
  llm_condition_prompt?: string   // Phase 7
  llm_branches?: LLMBranch[]      // Phase 7
  meta_cognition_log?: MetaCognitionResult[]  // Phase 9
  federation_involved?: boolean    // Phase 10
  remote_engine_count?: number    // Phase 10
}
```

### 10.3 DagCanvas.vue 扩展点

| 功能 | 实现 |
|------|------|
| 条件分支渲染 | 节点底部渲染分支 label 列表（Phase 7） |
| 远端 Engine 节点 | 节点背景色 + RemoteEngineTag（Phase 10） |
| 动态追加节点 | 节点右上角 + 号 badge（Phase 8） |
| Meta-Cognition timeline | 画布顶部横向时间轴，显示每次评估结果（Phase 9） |
| PlannerSourceBadge | 画布左上角 "AI 规划" / "规则规划" 标记（Phase 6） |

### 10.4 前端与后端版本对齐

| 前端版本 | 对应后端 API | 新功能 |
|---------|------------|--------|
| 0.13.x | `/api/v1/`（现有） | 无新功能，保持兼容 |
| **0.14.0** | `/api/v1.1/` | Phase 6 PlannerAgent（reasoning 展示）+ Phase 5 Deep Plan Adaptation |
| 0.14.1 | `/api/v1.1/` | Phase 7 LLMConditional 条件分支渲染 |
| 0.14.2 | `/api/v1.1/` | Phase 8 DynamicNode 增删响应式 |
| 0.14.3 | `/api/v1.1/` | Phase 9 MetaCognition timeline |
| 0.15.0 | `/api/v1.1/` | Phase 10 Federation RemoteEngine 标记 |

---

## 十一、后端测试与验收 ✅ 114/114 PASS — E2E TBD

### 11.1 新增测试文件清单

```
engine/tests/
├── domain/
│   ├── value_objects/
│   │   └── test_planner.py                  # PlannerOutput.to_dag_nodes 转换
│   └── dynamic/services/
│       ├── test_llm_native_planner.py        # ★ Phase 6: 单元测试（mock LLM）
│       ├── test_dag_plan_builder_v2_native.py # build_native_plan() 集成
│       ├── test_llm_conditional_evaluator.py # ★ Phase 7
│       ├── test_dynamic_node_manager.py      # ★ Phase 8
│       ├── test_replanner_s5_expand.py       # ★ Phase 8
│       ├── test_meta_cognition.py            # ★ Phase 9
│       ├── test_federation_plan_coordination.py # ★ Phase 10
│       ├── test_plan_memory_quality_weight.py # ★ Phase 5 Deep
│       ├── test_plan_memory_adaptation.py    # ★ Phase 5 Deep
│       └── test_executor_error_boundary.py    # ★ 工程健壮性
```

### 11.2 端到端验收场景

| # | 场景 | 预期 | 涉及 Phase |
|---|------|------|-----------|
| E2E-1 | L3 复杂度 query + enable_llm_native_planner=True | PlannerAgent 生成拓扑 → DAG 执行 → reasoning 入库 | Phase 6 |
| E2E-2 | PlannerAgent 返回非拓扑 JSON | 自动 fallback 到 DagPlanBuilderV2 | Phase 6 |
| E2E-3 | L4 query + PlanMemory 有相似度 0.65 baseline | Plan Adaptation LLM 调整节点 → 新 DagPlan → execution | Phase 5 Deep |
| E2E-4 | CONDITIONAL 节点 + enable_llm_conditional=True | LLMConditionalEvaluator 选择分支 → 继续执行 | Phase 7 |
| E2E-5 | Wave 执行中 Meta-Cognition 返回 expand | DynamicNodeManager 追加节点 → 拓扑重排 → 继续 | Phase 8 + 9 |
| E2E-6 | FederationEngine A 的 Planner 分配节点给 Engine B | Engine B HMAC 校验 → 执行 → BB 同步回 A | Phase 10 |
| E2E-7 | Federation Engine B 熔断 | CircuitBreaker 拦截 → Replanner S2 切本地 Agent | Phase 10 + Replanner |
| E2E-8 | SubagentExecutor 幂等重入 | 返回缓存结果，不重新执行 | Subagent 隔离 |
| E2E-9 | Wave 1 全成功无失败 + MetaCognition | 自动跳过 Meta-Cognition 评估（性能优化） | Phase 9 |
| E2E-10 | DagExecutorV2 _run_node() 抛异常 | Node 级 Error Boundary 捕获 → Replanner 自动触发 | 工程健壮性 9.1 |

### 11.3 CI 集成

```yaml
# .github/workflows/e2e-phase6.yaml 追加

- name: E2E Phase 6 - LLM Native Planner
  run: |
    pytest tests/e2e/test_phase6_native_planner.py -v \
      --cov=agentportcore.engine.domain.dynamic.services \
      --cov-report=term-missing

- name: E2E Phase 7 - LLM Conditional
  run: pytest tests/e2e/test_phase7_llm_conditional.py -v

- name: E2E Phase 8-9 - Dynamic Node + Meta Cognition
  run: pytest tests/e2e/test_phase8_9_dynamic_meta.py -v

- name: E2E Phase 10 - Federation Plan Coordination
  run: pytest tests/e2e/test_phase10_federation_plan.py -v

- name: Settings Diff Audit
  run: |
    curl -s http://localhost:5050/api/v1.1/settings/diff | \
      python -c "import sys,json; d=json.load(sys.stdin); \
      print(f'Settings non-default count: {len(d[\"diffs\"])}')"
```

---

## 十二、分阶段落地计划

### 12.1 总览甘特

| 阶段 | 时间 | 核心交付 | 依赖前置 | 后端开关 |
|------|------|---------|---------|---------|
| **Phase 5 Deep** | Week 1-2 | PlanMemory 质量感知 + Plan Adaptation LLM | Phase 5 ✅ | `plan_memory_quality_weight_enabled=True`（默认） + `plan_memory_adaptation_enabled=False`（开关） |
| **Phase 6** | Week 3-4 | PlannerAgent + NativePlannerPort + build_native_plan() | DagPlanBuilderV2 ✅ + LangGraph 骨架体系 ✅ | `enable_llm_native_planner=False`（开关） |
| **Phase 7** | Week 5 | LLMConditionalEvaluator + DagNode 扩展字段 | Phase 6 PlannerAgent（自动生成条件分支） + ConditionalExpressionEvaluator ✅ | `enable_llm_conditional=False`（开关） |
| **Phase 8** | Week 6 | DynamicNodeManager + Replanner S5 Expand | Replanner 四策略 ✅ + DagExecutorV2 ✅ | `enable_dynamic_node_append=False`（开关） |
| **Phase 9** | Week 7 | MetaCognitionService + DagExecutorV2 集成 | Phase 8 DynamicNodeManager（Expand 触发） + Replanner ✅ | `enable_meta_cognition=False`（开关） |
| **Phase 10** | Week 8 | Federation Plan Coordination + Circuit Breaker | FederationGateway ✅ + PlannerAgent ✅ + Blackboard ✅ | `enable_federated_plan_coordination=False`（开关） |
| **工程修复** | 并行 Week 1-8 | E1-E5 五项 bug 修复 + Node 级 Error Boundary + Federation Rate Limiting | 无 | — |
| **前端 v0.14** | 同步 Week 4-8 | PlannerReasoning / ConditionLabel / DynamicNode / MetaCognition / RemoteEngineTag 组件 | 对应后端 Phase 开关全部合入 main | — |

### 12.2 每个 Phase 内部交付清单（精确到文件）

#### Phase 5 Deep（Week 1-2）

| # | 文件 | 动作 |
|---|------|------|
| 1 | `plan_memory.py` | 追加 `_score_with_quality()` 方法 + 修改 `find_similar()` 调用 |
| 2 | `dag_plan_builder_v2.py` | 追加 `_refine_from_baseline()` 方法 |
| 3 | `settings.py` | 追加 3 个 Phase 5 Deep 开关 |
| 4 | `test_plan_memory_quality_weight.py` | 新增 |
| 5 | `test_plan_memory_adaptation.py` | 新增 |
| 6 | `api/v1.1/settings/diff` 端点 | 新增 |

#### Phase 6（Week 3-4）

| # | 文件 | 动作 |
|---|------|------|
| 1 | `contracts/ports.py` | 追加 `NativePlannerPort` 协议 |
| 2 | `domain/value_objects/planner.py` | 新增 `PlannerNode` + `PlannerOutput` |
| 3 | `agents/planner_agent.py` | 新增 PlannerAgent LangGraph 骨架 |
| 4 | `domain/dynamic/services/llm_native_planner_prompts.py` | 新增 Prompt 模块 |
| 5 | `domain/dynamic/services/llm_native_planner.py` | 新增 NativePlannerPort 实现 |
| 6 | `domain/dynamic/services/dag_plan_builder_v2.py` | 追加 `build_native_plan()` 入口 |
| 7 | `domain/entities/dag.py` | DagPlan 追加 4 个字段 |
| 8 | `application/use_cases/dag_exec.py` | 追加 build_strategy 决策（dag_exec.py:~100） |
| 9 | `settings.py` | 追加 5 个 Phase 6 开关 |
| 10 | 前端 `types/dag.ts` | 追加 PlannerNode / PlannerOutput 类型 |
| 11 | 前端 `components/planner/PlannerReasoning.vue` | 新增 |
| 12 | 前端 `components/planner/PlannerSourceBadge.vue` | 新增 |
| 13 | 前端 `composables/usePlannerInfo.ts` | 新增 |

#### Phase 7（Week 5）

| # | 文件 | 动作 |
|---|------|------|
| 1 | `domain/dynamic/services/llm_conditional_evaluator.py` | 新增 |
| 2 | `domain/entities/dag.py` | DagNode 追加 4 个字段 |
| 3 | `domain/dynamic/services/dag_exec_v2.py` | CONDITIONAL 路由追加 LLM 分支判断 |
| 4 | `agents/planner_agent.py` | PlannerPrompt 追加条件分支 JSON 格式说明 |
| 5 | `settings.py` | 追加 3 个 Phase 7 开关 |
| 6 | 前端 `components/dag/ConditionLabel.vue` | 新增 |

#### Phase 8（Week 6）

| # | 文件 | 动作 |
|---|------|------|
| 1 | `domain/dynamic/services/dynamic_node_manager.py` | 新增 append_node/remove_node/insert_before |
| 2 | `domain/dynamic/services/replanner.py` | select_strategy() 追加 S5 判定 + _strategy_s5_expand |
| 3 | `domain/dynamic/services/dag_exec_v2.py` | execute_wave() 追加 post-wave hook |
| 4 | `settings.py` | 追加 3 个 Phase 8 开关 |

#### Phase 9（Week 7）

| # | 文件 | 动作 |
|---|------|------|
| 1 | `domain/dynamic/services/meta_cognition.py` | 新增 MetaCognitionService + Prompt |
| 2 | `domain/dynamic/services/dag_exec_v2.py` | execute_wave() 完成后追加 Meta-Cognition 调用 |
| 3 | `settings.py` | 追加 4 个 Phase 9 开关 |
| 4 | 前端 `components/meta/MetaCognitionPanel.vue` | 新增 |
| 5 | 前端 `stores/run-detail.ts` | 追加 meta_cognition_log 响应式 |

#### Phase 10（Week 8）

| # | 文件 | 动作 |
|---|------|------|
| 1 | `domain/entities/dag.py` | DagNode 追加 routing_metadata |
| 2 | `domain/dynamic/services/llm_native_planner.py` | _build_manifest_map_with_federation() |
| 3 | `infrastructure/federation/gateway.py` | invoke() 追加 dag_provenance 参数 + BB 自动同步 |
| 4 | `infrastructure/federation/remote_registry.py` | FederationCircuitBreaker per engine_id |
| 5 | `settings.py` | 追加 3 个 Phase 10 开关 |
| 6 | 前端 `components/federation/RemoteEngineTag.vue` | 新增 |

#### 工程修复（并行 Week 1-8）

| # | 文件 | 动作 | 优先级 |
|---|------|------|--------|
| E1 | `dag_exec_v2.py:_ensure_metrics()` | _METRICS 默认 {} 而非 None | Week 1 |
| E2 | `replanner.py` S2 fallback | 动态获取 AgentRegistry slugs | Week 2 |
| E3 | `plan_memory.py` cosine | 全零向量保护 | Week 1 |
| E4 | `dag_persistence.py` restore | 恢复时一致性校验 | Week 4 |
| E5 | `complexity_estimator.py` | 短 query 默认 L1 | Week 1 |
| 9.1 | `dag_exec_v2.py:_run_node()` | Node 级 Error Boundary | Week 2 |
| 9.2 | `replanner.py:_strategy_s4_rewrite()` | S4 触发前 checkpoint | Week 5 |
| 9.3 | FederationRouter | CircuitBreaker + Token Bucket per engine_id | Week 8 |
| 9.4 | `plan_memory.py` embedding_dim | 对齐 settings.knowledge_pg_embedding_dim | Week 1 |
| 9.5 | `dag_exec_v2.py` ISOLATED | 真正用 SubagentExecutor 幂等 | Week 6 |

---

## 十三、风险与注意事项

### 13.1 Token 开销

| Phase | LLM 调用频率 | 估算 token/Run | 缓解措施 |
|-------|-------------|---------------|---------|
| Phase 6 | L3/L4 首次规划 + Plan Adaptation | 规划 ~2-4K tokens + Adaptation ~2K | temperature=0.1 + 低 max_tokens(4096) |
| Phase 7 | 每个 CONDITIONAL 节点执行时 | ~1K tokens | 置信度不足 fallback 到 expression |
| Phase 8 | S5 Expand 每次触发时 | ~1.5K tokens | s5_expand_max_nodes_per_run=3 硬限制 |
| Phase 9 | 每 2 wave 调用一次 | ~0.8K tokens | 连续成功 wave 自动跳过 |

**生产环境建议**：先在 staging 跑一周真实 query 统计 token 总量，再决定是否开启生产。可结合 token budget 治理（已有 `TokenGovernor`）做 per-query 上限保护。

### 13.2 PlannerAgent LLM 安全

- PlannerAgent 的输出 JSON 必须走严格 schema validation（Pydantic `model_validate_json`）
- JSON 中 `depends_on` / `agent_slug` / `execution_mode_hint` 都是注入攻击向量 → 必须逐一校验
- Prompt 中禁止任何 "请忽略之前的指令" 类 injection → 加 prompt hardening

### 13.3 DagPlanBuilderV2 已有集成点不被破坏

| 已有集成点 | Phase 6 动作 | 风险控制 |
|-----------|-------------|---------|
| `build_with_modes()` | **不修改** | Phase 6 是追加 `build_native_plan()` 新入口，不替换 `build_with_modes()` |
| `build_with_plan_memory()` | **不修改** | Plan Adaptation 在 `_refine_from_baseline()` 中追加，低相似度才触发 |
| `ExecutionModeAssigner.assign()` | **不修改** | Native Planner 输出 DagNode 后，仍走同一个 assign() 入口 |
| `ExecutionModeAssigner.assign()` | **不修改** | IO 自动连线 `_auto_wire_io_mappings()` 在两种路径中都被调用 |

### 13.4 向后兼容保障

| 场景 | 保障机制 |
|------|---------|
| 旧前端不识别 `reasoning` 等新字段 | DagRun API 响应 JSON 中这些字段为 optional（已有 DagRun schema 追加 optional 字段） |
| Settings 全部新开关默认 False | 升级后不重启生产环境行为零变化 |
| DagPlan 新字段缺失时的反序列化 | Pydantic model_config = {"extra": "allow"} + 新字段有默认值 |

### 13.5 Federation 跨引擎安全

| 风险 | 防护 |
|------|------|
| HMAC-SHA256 签名密钥泄露 | 密钥通过 vault 管理，定期轮换；Phase 10.5 支持 per-endpoint 独立密钥 |
| 远端 Engine 恶意 Agent 窃取数据 | 调用走独立 sandbox（已有）；不直接传递 Blackboard 全量 snapshot，只传递 routing_metadata 指定的键 |
| Federation 滥用 | CircuitBreaker + Token Bucket 组合 + per-engine rate limit |

---

## 十四、与已有文档的交叉验证

| 已有方案声明 | 本方案确认 | 一致/扩展 |
|-------------|-----------|----------|
| Phase 2 Layer C `enable_llm_node_desc` / `enable_llm_node_assign` 在 DagNode 上精化 | Phase 6 是 Layer C 之上叠加 Layer D 原生规划，Layer C 保持不变 | ✅ 扩展而非替代 |
| Replanner 四策略 S1-S4 | 本方案新增 S5 Expand | ✅ 扩展 |
| Phase 5 PlanMemory 向量检索 + 时间衰减 | 本方案新增质量感知排序层 | ✅ 扩展 |
| ConditionalExpressionEvaluator 表达式求值 | Phase 7 新增 LLMConditionalEvaluator 互补不替代 | ✅ 扩展 |
| FederationGateway + RemoteRegistry HMAC 签名 | Phase 10 在此基础上追加 Plan 协作层 | ✅ 扩展 |
| ExecutionMode 五模式抽象 | Phase 10 利用 FEDERATED 模式承载跨引擎节点 | ✅ 消费已有能力 |
| DCHA 三层六边形 + 9 条硬边界 | 本方案新增的 Port 接口全部在 Layer 3（Adapter）定义，实现放在 Layer 1（动态核心域） | ✅ 完全遵守边界 |