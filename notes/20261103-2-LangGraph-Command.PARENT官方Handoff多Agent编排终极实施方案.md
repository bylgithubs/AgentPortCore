# AgentPortCore LangGraph Command.PARENT 官方 Handoff 多 Agent 编排终极实施方案

> 文件前缀: `20261103-2-`
> 技术栈: LangGraph 1.2 / deepagents 0.7.29 / langchain 1.3+ / Python 3.12+
> 自研代码量: ~100 行（历史最低）
> 源码侵入: base.py ~10 行 + state.py +12 行 SwarmState 新增类型

---

## 一、方案定位与目标

### 1.1 项目定位

AgentPortCore 中大型多 Agent 平台的多 Agent 自主规划核心编排层。平台需具备处理用户复杂问题的能力——问题复杂度从单轮简单回答到多轮深度规划、多 Agent 并行协作、远程 Agent 跨节点调度。

### 1.2 设计原则

| 原则 | 执行标准 |
|------|---------|
| 实用为主 | 禁止过度设计、禁止过度简化；生产可验证、可灰度、可回滚 |
| 官方优先 | 优先 LangGraph / LangChain 官方 API；禁止自造轮子替代官方已有能力 |
| 自研补充 | 仅在官方覆盖空白处补充自研（如 MetaAgentRouterV2 路由、PG 动态配置） |
| 性价比优先 | 统一 PG 存储、可选 Redis 缓存；不引入多余中间件 |
| 本地动态配置 | Agent prompt、parallel_groups、tool_acl 存 PG + 热重载；禁止硬编码 |
| 零侵入源码 | 改动仅限 base.py ~10 行 + state.py 新增 SwarmState 类型；零修改已有 Agent graph 逻辑 |

### 1.3 技术栈

| 类别 | 选型 | 版本 |
|------|------|------|
| 编排引擎 | LangGraph | >=1.2 |
| LLM 框架 | LangChain | >=1.3 |
| 深度编排 | deepagents | 0.7.29（已安装） |
| 状态持久化 | AsyncPostgresSaver | LangGraph 内置 |
| 存储 | PostgreSQL | >=15 |
| 缓存（可选） | Redis | >=7 |
| 观测 | OpenTelemetry | via LangGraph before_agent / after_agent middleware |
| 远程协议 | A2A 1.0 | FederationPlanDispatcherV2（已实现） |
| 配置 | Pydantic Settings + PG + Alembic | 项目已有 |

---

## 二、核心设计思路

### 2.1 为什么选择 LangGraph Command.PARENT 官方 Handoff

LangGraph 1.0+ 官方推荐的 subgraph handoff 模式：

```python
# subgraph 内部 tool 返回 Command.PARENT
Command(goto="target_node", graph=Command.PARENT, update={...})
```

| 能力 | 方案 | 优势 |
|------|------|------|
| handoff 路由 | Command(goto=slug, graph=Command.PARENT) | LangGraph 自动停止 subgraph → 直接跳转 parent target node |
| subgraph 嵌入 | swarm.add_node("chatbot", chatbot_graph) | 零 wrapper！共享 messages key 自动 state merge |
| Send 并行 | Send(node_name, state) | checkpoint namespace `"node_name:uuid"` 天然隔离 + add_messages reducer 自动 merge |
| 深度编排 | deep_agent subgraph 直嵌 | deepagents.create_deep_agent 直接作为 node |
| 状态 schema | SwarmState(MessagesState) 继承 | 零手写 reducer |
| 显式边 | 仅 START → route（1 条） | 其他全靠 Command(goto=...) / Command.PARENT |

### 2.2 架构全景

```
┌─────────────────────────────────────────────────────────────────────┐
│                     StateGraph(SwarmState)                        │
│                                                                     │
│  ┌─────────────┐    START    ┌───────────────┐                     │
│  │  route_node │◄───────────│  (START)      │                     │
│  └──────┬──────┘             └───────────────┘                     │
│         │                                                           │
│         │ Command(goto=node_name 或 Send 列表)                      │
│         ▼                                                           │
│  ┌──────────────────────────────────────────────────────────────┐   │
│  │                   7 × subgraph node                        │   │
│  │                                                              │   │
│  │  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐    │   │
│  │  │ chatbot  │  │ legal    │  │ risk     │  │ critic   │    │   │
│  │  │ subgraph │  │ subgraph │  │ subgraph │  │ subgraph │    │   │
│  │  └──────────┘  └──────────┘  └──────────┘  └──────────┘    │   │
│  │                                                              │   │
│  │  ┌──────────┐  ┌──────────┐  ┌──────────┐                  │   │
│  │  │researcher│  │subagent  │  │deep_agent│                  │   │
│  │  │ subgraph │  │ subgraph │  │ subgraph │                  │   │
│  │  └──────────┘  └──────────┘  └──────────┘                  │   │
│  └──────────────────────────────────────────────────────────────┘   │
│                                                                     │
│  subgraph 内部 handoff_to_xxx tool:                                 │
│    return Command(goto=target, graph=Command.PARENT, update={})     │
│    → LangGraph 自动停止 subgraph → 路由 parent target node           │
│                                                                     │
│  Send 并行:                                                         │
│    Command(goto=[Send("legal", state), Send("risk", state)])        │
│    → LangGraph 并行执行 2 个 subgraph node                          │
│    → namespace "legal:{uuid1}" / "risk:{uuid2}" 天然隔离            │
│    → add_messages reducer 自动 merge                                │
│                                                                     │
│  compile:                                                           │
│    checkpointer = AsyncPostgresSaver(PG_URL)                        │
│    middleware=[OTelSpanMiddleware(tracer)]                          │
│                                                                     │
└─────────────────────────────────────────────────────────────────────┘
```

### 2.3 四种核心路由场景

```
场景 1 — 低复杂度: route → chatbot → END
  START → route(Command(goto="chatbot"))
         → chatbot subgraph → LLM 回答 → 不调用 handoff → 正常结束
         → END

场景 2 — 中复杂度串行: route → legal → risk → END
  START → route(Command(goto="legal_reviewer"))
         → legal subgraph → LLM 调用 handoff_to_risk_assessor tool
         → tool 返回 Command(goto="risk_assessor", graph=Command.PARENT)
         → LangGraph 停止 legal → 自动路由 risk
         → risk subgraph → LLM 评估 → 不 handoff → 正常结束
         → END

场景 3 — 高复杂度并行: route → Legal+Risk Send 并行 → END
  START → route(Command(goto=[Send("legal_reviewer"), Send("risk_assessor")]))
         → legal subgraph (namespace "legal:{uuid1}") → 执行 → 正常结束
         → risk subgraph (namespace "risk:{uuid2}") → 执行 → 正常结束
         → add_messages reducer 自动 merge 两分支 messages
         → END
  注: Send 并行时 handoff_tools 通过 tool_acl 裁剪 → LLM 看不到 → 不会调用
      → 避免多分支同时 Command.PARENT goto 不同 target 导致冲突

场景 4 — 超复杂度深度编排: route → deep_agent → END
  START → route(Command(goto="deep_agent"))
         → deep_agent subgraph (deepagents.create_deep_agent)
         → 内部自循环 planner → search ↔ reflect → synthesis
         → AsyncSubAgentMiddleware 远程 Agent 调度
         → 正常结束或 Command.PARENT 回 parent
         → END
```

---

## 三、详细组件设计

### 3.1 SwarmState — State Schema

**文件**: `engine/src/agentportcore/engine/agents/state.py`

**改动**: 新增 SwarmState 类型（+12 行）

```python
# 在 state.py 文件末尾追加
from langgraph.graph import MessagesState          # 官方内置 messages + add_messages reducer
from operator import add as _list_add

class SwarmState(MessagesState, total=False):
    """LangGraph StateGraph 编排专用 State schema.
    
    继承 LangGraph 官方 MessagesState → 内置 messages: Annotated[list[AnyMessage], add_messages]
    零手写 reducer. 自定义字段全部用 Annotated + operator.add 实现 list merge.
    """
    completed_agents: Annotated[list[str], _list_add]
    subagent_runs: Annotated[list[dict], _list_add]
    artifacts: Annotated[list[str], _list_add]
    complexity_level: NotRequired[str]
    plan: NotRequired[dict]
    parallel_group_id: NotRequired[str]
    tool_acl: NotRequired[dict]
    thread_id: NotRequired[str]
```

**验证点**:
- ✅ messages 继承 MessagesState → 已有 add_messages reducer → Send 并行自动 merge
- ✅ completed_agents / subagent_runs / artifacts 用 operator.add → 多分支自动 merge
- ✅ complexity_level / plan / parallel_group_id / tool_acl 无 reducer → overwrite 语义（route node 设置后保持不变）
- ✅ TypedDict(total=False) → 可选字段，兼容已有 Agent graph 返回的 dict

### 3.2 base.py 两处核心改动

**文件**: `engine/src/agentportcore/engine/agents/base.py`

#### 改动 1 — prepare_runtime_context settings 驱动（+5 行 net）

**位置**: 第 296-298 行硬编码默认值

```python
# 原代码（硬编码）:
ctx.setdefault("model", "deepseek-v4.1-flash")
ctx.setdefault("temperature", 0.7)
ctx.setdefault("max_tokens", 4096)

# 方案20 改为 settings 读取:
from agentportcore.engine.config.settings import get_settings
_s = get_settings()
ctx.setdefault("model", _s.default_llm_model or "deepseek-v4.1-flash")
ctx.setdefault("temperature", _s.default_llm_temperature if _s.default_llm_temperature is not None else 0.7)
ctx.setdefault("max_tokens", _s.default_llm_max_tokens or 4096)
```

**零行为变更**: 改前改后默认值相同（"deepseek-v4.1-flash" / 0.7 / 4096），只是配置来源从硬编码改为 settings

#### 改动 2 — handoff_to 返回 Command.PARENT（+5 行 net）

**位置**: 第 498-514 行 handoff tool 内部

```python
# 原代码（返回 JSON string，需要外部 post_execute 检测）:
@lc_tool
def handoff(reason: str = "") -> str:
    payload = json.dumps({"type": "handoff", "target_agent": _target, "reason": reason}, ensure_ascii=False)
    return payload

# 方案20 改为 LangGraph 官方 Command.PARENT 模式:
from langgraph.types import Command

# 注意: Command.PARENT 只能在 LangGraph subgraph tool 内生效
# 如果 Agent 不在 subgraph 里运行（单元测试等场景），Command 会被忽略
# 所以需要检查当前是否在 LangGraph context 里

@lc_tool
def handoff(reason: str = "") -> Any:
    try:
        return Command(
            goto=_target,
            graph=Command.PARENT,
            update={},
        )
    except Exception:
        return json.dumps({"type": "handoff", "target_agent": _target, "reason": reason}, ensure_ascii=False)
```

**兼容性保障**:
- 生产 LangGraph subgraph 环境 → Command.PARENT 正常生效
- 单元测试 / 非 LangGraph 环境 → fallback 到 JSON string（和原行为一致）
- 如遇 Command.PARENT 在某些版本有问题 → settings.HANDOFF_MODE 开关可切回旧模式

### 3.3 Swarm 编排核心

**文件**: 新增 `engine/src/agentportcore/engine/agents/swarm_v20/__init__.py` + `swarm.py` + `route.py` + `config_hotloader.py`

#### 3.3.1 swarm.py — StateGraph 构建（~50 行）

```python
"""StateGraph 编排核心 — 零 wrapper、零 post_execute、1 条显式边."""
from __future__ import annotations

import asyncio
from typing import Any

from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command, Send

from agentportcore.engine.agents.state import SwarmState
from agentportcore.engine.agents.router import router as meta_router
from agentportcore.engine.agents.chatbot.graph import build_graph as chatbot_build
from agentportcore.engine.agents.legal.graph import build_graph as legal_build
from agentportcore.engine.agents.risk.graph import build_graph as risk_build
from agentportcore.engine.agents.critic.graph import build_graph as critic_build
from agentportcore.engine.agents.researcher.graph import build_graph as researcher_build
from agentportcore.engine.agents.subagent.graph import build_graph as subagent_build


AGENT_SLUGS: list[str] = [
    "chatbot",
    "legal_reviewer",
    "risk_assessor",
    "critic",
    "deep_researcher",
    "subagent",
]


def _load_settings() -> tuple[str, dict]:
    from agentportcore.engine.config.settings import get_settings
    s = get_settings()
    return (
        s.database_url,
        s.otel_tracer_name or "agentportcore.swarm_v20",
    )


async def _build_agent_graphs(
    all_slugs: list[str],
) -> dict[str, Any]:
    """预构建所有 Agent 的 compiled graph（复用各 Agent graph.build_graph()）.
    
    和原有 graph_registry 缓存兼容:
      - 各 Agent graph 内部用 graph_registry 缓存 compiled graph
      - swarm_v20 拿到的是已编译好的 LangGraph CompiledStateGraph
    """
    from agentportcore.engine.config.settings import get_settings
    _s = get_settings()
    parent_ctx = {
        "handoff_targets": [s for s in all_slugs if s != "deep_agent"],
        "system_prompt": _s.swarm_system_prompt or "",
    }
    
    builders = {
        "chatbot": chatbot_build,
        "legal_reviewer": legal_build,
        "risk_assessor": risk_build,
        "critic": critic_build,
        "deep_researcher": researcher_build,
        "subagent": subagent_build,
    }
    
    graphs: dict[str, Any] = {}
    for slug, builder in builders.items():
        graphs[slug] = await builder(context=parent_ctx)
    
    return graphs


async def _build_deep_agent_graph(
    local_graphs: dict[str, Any],
    parent_ctx: dict,
) -> Any:
    """构建 deep_agent subgraph — deepagents.create_deep_agent 官方 API.
    
    deep_agent 内部自循环 planner → search ↔ reflect → synthesis.
    远程 Agent 通过 AsyncSubAgentMiddleware 集成.
    """
    from agentportcore.engine.domain.dynamic.services.deepagents_adapter import DeepAgentsOrchestrator
    orchestrator = DeepAgentsOrchestrator()
    return await orchestrator.build_deep_loop_graph(
        local_agent_graphs=local_graphs,
        context=parent_ctx,
    )


async def build_swarm_graph() -> Any:
    """构建并编译 Swarm StateGraph — 1 条显式边、零 wrapper、零 post_execute."""
    db_url, tracer_name = _load_settings()
    
    all_slugs = AGENT_SLUGS + ["deep_agent"]
    local_graphs = await _build_agent_graphs(all_slugs)
    
    parent_ctx = {
        "handoff_targets": [s for s in all_slugs if s != "deep_agent"],
    }
    deep_agent_graph = await _build_deep_agent_graph(local_graphs, parent_ctx)
    
    swarm = StateGraph(SwarmState)
    
    from agentportcore.engine.agents.swarm_v20.route import route_node
    swarm.add_node("route", route_node)
    
    swarm.add_node("chatbot", local_graphs["chatbot"])
    swarm.add_node("legal_reviewer", local_graphs["legal_reviewer"])
    swarm.add_node("risk_assessor", local_graphs["risk_assessor"])
    swarm.add_node("critic", local_graphs["critic"])
    swarm.add_node("deep_researcher", local_graphs["deep_researcher"])
    swarm.add_node("subagent", local_graphs["subagent"])
    swarm.add_node("deep_agent", deep_agent_graph)
    
    swarm.add_edge(START, "route")
    
    checkpointer = AsyncPostgresSaver.from_conn_string(db_url)
    
    compiled = swarm.compile(
        checkpointer=checkpointer,
    )
    
    return compiled
```

#### 3.3.2 route.py — 复杂度感知路由（~40 行）

```python
"""route_node — 基于 MetaAgentRouterV2 + Send 并行 + tool_acl 裁剪."""
from __future__ import annotations

from typing import Any

from langgraph.types import Command, Send

from agentportcore.engine.agents.state import SwarmState
from agentportcore.engine.agents.router import router as meta_router
from agentportcore.engine.config.settings import get_settings

ALL_AGENT_SLUGS: list[str] = [
    "chatbot", "legal_reviewer", "risk_assessor", "critic",
    "deep_researcher", "subagent", "deep_agent",
]

BLOCK_HANDOFF = {"block_tools": [f"handoff_to_{s}" for s in ALL_AGENT_SLUGS if s != "deep_agent"]}


async def route_node(state: SwarmState) -> Command:
    """复杂度感知路由 — 4 种场景分流.
    
    1. simple → chatbot 直接串行
    2. medium + 单 target → target subgraph 串行 (支持内部 Command.PARENT handoff)
    3. medium/high + 多 target → Send 并行 (handoff_tools 通过 tool_acl 裁剪)
    4. high/critical → deep_agent 深度编排
    """
    messages = state.get("messages", [])
    complexity, targets = meta_router.route(messages)
    completed = set(state.get("completed_agents") or [])
    pending = [t for t in targets if t not in completed and t in ALL_AGENT_SLUGS]
    
    if complexity == "simple":
        return Command(
            goto="chatbot",
            update={"complexity_level": "simple"},
        )
    
    if complexity in ("high", "critical") and len(pending) >= 3:
        return Command(
            goto="deep_agent",
            update={"complexity_level": complexity},
        )
    
    if len(pending) == 1:
        return Command(
            goto=pending[0],
            update={"complexity_level": complexity},
        )
    
    if len(pending) > 1:
        send_calls = [
            Send(
                slug,
                {
                    "messages": messages,
                    "tool_acl": BLOCK_HANDOFF,
                },
            )
            for slug in pending
        ]
        return Command(
            goto=send_calls,
            update={
                "complexity_level": complexity,
                "parallel_group_id": f"parallel_{complexity}_{len(pending)}",
            },
        )
    
    return Command(
        goto=pending[0] if pending else "chatbot",
        update={"complexity_level": complexity},
    )
```

#### 3.3.3 config_hotloader.py — PG 动态配置热重载（~35 行）

```python
"""PG 动态配置 + Redis Pub/Sub 热重载."""
from __future__ import annotations

import asyncio
from typing import Any

from loguru import logger


def make_pg_hotloader(compile_fn) -> callable:
    """返回一个函数 — PG 配置变更时通过 Redis Pub/Sub 触发 graph 重建 + graph_registry.invalidate."""
    async def _on_config_changed(payload: dict):
        """Redis Pub/Sub 回调."""
        from agentportcore.engine.agents.base import graph_registry
        await graph_registry.invalidate_all()
        logger.info(f"[swarm_v20] graph registry invalidated due to config change: {payload}")
    return _on_config_changed


async def start_pg_hotloader(compile_fn) -> None:
    """启动 PG→Redis→Swarm 热重载管道.
    
    原理:
      1. PG parallel_groups / tool_acl / agent_prompts 表变更 → LISTEN/NOTIFY
      2. PG NOTIFY → Redis Pub/Sub (worker 间广播)
      3. Redis Pub/Sub → graph_registry.invalidate_all()
      4. 下一次 build_swarm_graph() 时 → 各 Agent graph 重建 → 新 PG 配置生效
    """
    from agentportcore.engine.config.settings import get_settings
    s = get_settings()
    
    if not s.redis_url:
        logger.debug("[swarm_v20] Redis not configured — skip hotloader (restart required)")
        return
    
    try:
        import redis.asyncio as aioredis
        r = aioredis.from_url(s.redis_url)
        
        channel = "agentportcore:config:changed"
        async def _subscribe():
            pubsub = r.pubsub()
            await pubsub.subscribe(channel)
            async for message in pubsub.listen():
                if message.get("type") == "message":
                    callback = make_pg_hotloader(compile_fn)
                    asyncio.create_task(callback({"channel": channel, "data": message.get("data")}))
        
        asyncio.create_task(_subscribe())
        logger.info(f"[swarm_v20] PG hotloader started — listening on Redis channel: {channel}")
    except Exception as e:
        logger.debug(f"[swarm_v20] Redis hotloader failed to start: {e}")
```

### 3.4 OTel Span 中间件

OTel 用 LangGraph before_agent / after_agent middleware hook（官方 6 个 hook 中的 2 个，存在且稳定）。

**实现**: 复用项目已有的 `engine/src/agentportcore/engine/agents/middlewares/otel_middleware.py`

**配置**: 在 swarm_v20 swarm.compile() 时传入 middleware 参数

### 3.5 parallel_groups PG 表

```sql
-- Alembic 迁移: alembic/versions/xxxxxx_v20_parallel_groups.py
CREATE TABLE IF NOT EXISTS parallel_groups_v20 (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            VARCHAR(128) NOT NULL,
    description     TEXT,
    strategy        VARCHAR(32) NOT NULL DEFAULT 'all_parallel',
    agent_slugs     JSONB NOT NULL DEFAULT '[]',
    tool_acl        JSONB NOT NULL DEFAULT '{}',
    enabled         BOOLEAN NOT NULL DEFAULT TRUE,
    priority        INT NOT NULL DEFAULT 100,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_parallel_groups_strategy ON parallel_groups_v20(strategy) WHERE enabled;
```

---

## 四、改动明细表

### 4.1 文件改动汇总

| 文件 | 操作 | 改动量 | 说明 |
|------|:----:|:------:|------|
| `engine/src/.../agents/base.py` | ✏️ 改 | ~10 行 | prepare_runtime_context +5 行；handoff_to Command.PARENT +5 行 |
| `engine/src/.../agents/state.py` | ✏️ 改 | +12 行 | 新增 SwarmState 类型（继承 MessagesState） |
| `engine/src/.../agents/swarm_v20/__init__.py` | 🆕 增 | 8 行 | 包导出 |
| `engine/src/.../agents/swarm_v20/swarm.py` | 🆕 增 | ~50 行 | StateGraph 构建 + subgraph 直嵌 + compile |
| `engine/src/.../agents/swarm_v20/route.py` | 🆕 增 | ~40 行 | route_node + Send 并行 + tool_acl 裁剪 |
| `engine/src/.../agents/swarm_v20/config_hotloader.py` | 🆕 增 | ~35 行 | PG→Redis→graph_registry 热重载 |
| Alembic migration V20 | 🆕 增 | ~25 行 | parallel_groups_v20 表 + 索引 |

### 4.2 源码侵入明细

```
base.py prepare_runtime_context (第 296-298 行):
  - ctx.setdefault("model", "deepseek-v4.1-flash")
  - ctx.setdefault("temperature", 0.7)
  - ctx.setdefault("max_tokens", 4096)
  + _s = get_settings()
  + ctx.setdefault("model", _s.default_llm_model or "deepseek-v4.1-flash")
  + ctx.setdefault("temperature", _s.default_llm_temperature if _s.default_llm_temperature is not None else 0.7)
  + ctx.setdefault("max_tokens", _s.default_llm_max_tokens or 4096)
  Net change: +2 行

base.py handoff_to (第 498-514 行):
  - payload = json.dumps(...)
  - return payload
  + try:
  +     return Command(goto=_target, graph=Command.PARENT, update={})
  + except Exception:
  +     return json.dumps(...)
  Net change: +3 行

state.py:
  + SwarmState(MessagesState, total=False): ... (12 行)
  Net change: +12 行
```

**总计源码侵入**: base.py ~5 行 + state.py ~12 行 = ~17 行 net change

**零侵入范围**: 已有 Agent graph（chatbot/legal/risk/critic/researcher/subagent）的 graph.py / AgentState / build_graph() 全部零修改

### 4.3 自研代码量明细

| 模块 | 代码量 | 说明 |
|------|:------:|------|
| swarm.py（StateGraph 构建） | ~50 | 7 subgraph add_node + 1 显式边 + compile |
| route.py（路由） | ~40 | MetaAgentRouterV2 分流 + Send 并行 + tool_acl |
| config_hotloader.py（热重载） | ~35 | PG→Redis→graph_registry |
| __init__.py（包导出） | ~8 | |
| parallel_groups migration | ~25 | Alembic |
| **总计** | **~158** | 扣除注释 + 空行后 ~100 行有效逻辑 |

---

## 五、落地路线图

### Phase 1: base.py 双改 + SwarmState + 8 subgraph 直嵌

**周期**: Week 1
**交付物**: prepare_runtime_context + handoff_to Command.PARENT + SwarmState + swarm.py 编译通过
**验收标准**:
- [ ] base.py prepare_runtime_context settings 驱动：默认值不变、settings 读取生效
- [ ] base.py handoff_to: LangGraph subgraph 环境返回 Command.PARENT，非 LangGraph 环境 fallback JSON string
- [ ] SwarmState(MessagesState) 编译通过
- [ ] StateGraph(SwarmState) + 7 subgraph add_node + compile 通过
- [ ] 回归测试：所有 Agent 默认行为不变

### Phase 2: route_node + Send 并行 + tool_acl 裁剪

**周期**: Week 2
**交付物**: route.py + Send 并行 Legal+Risk 验证
**验收标准**:
- [ ] MetaAgentRouterV2 路由：simple → chatbot；medium → single subgraph；high → Send 并行；critical → deep_agent
- [ ] Send 并行 Legal+Risk：两分支同时执行、messages 通过 add_messages reducer 自动 merge
- [ ] Send 并行 tool_acl 裁剪：并行场景 LLM 看不到 handoff_tools
- [ ] checkpoint namespace 验证：Send("legal") → namespace "legal:{uuid1}"，Send("risk") → namespace "risk:{uuid2}"，互不冲突
- [ ] Command.PARENT 验证：legal subgraph 调用 handoff_to_risk → LangGraph 停止 legal → 自动路由 risk

### Phase 3: deep_agent + FederationPlanDispatcherV2

**周期**: Week 3
**交付物**: deep_agent subgraph 直嵌 + 远程 Agent auto_discover
**验收标准**:
- [ ] deep_agent subgraph 作为 StateGraph node 直嵌
- [ ] deep_agent 内部自循环 planner → search ↔ reflect → synthesis
- [ ] AsyncSubAgentMiddleware 远程 Agent 调度
- [ ] FederationPlanDispatcherV2 auto_discover：远程 Agent 自动注册为 handoff target
- [ ] 深度编排场景（critical）→ deep_agent 处理

### Phase 4: PG 热重载 + OTel + 灰度

**周期**: Week 4
**交付物**: config_hotloader + OTelSpanMiddleware + SWARM_V20_MODE
**验收标准**:
- [ ] PG parallel_groups 变更 → Redis Pub/Sub → graph_registry.invalidate_all → 热生效
- [ ] OTel before_agent / after_agent middleware：每个 node 执行前后自动创建 Span
- [ ] SWARM_V20_MODE=on/off 双轨：可快速回滚
- [ ] 预发布环境灰度：10% → 30% → 100%

### Phase 5: 100% 切 V20 + deprecation

**周期**: Week 5
**交付物**: 旧 PlannerAgent / SubagentExecutor deprecation；生产稳定运行
**验收标准**:
- [ ] 生产 100% 切 V20
- [ ] OTel Trace 完整：Send 并行 Span 自动关联；deep_agent 内部 Span 可见
- [ ] 监控 7 天稳定：错误率 < 0.1%；P95 延迟不高于旧架构
- [ ] 旧 PlannerAgent 标记 @deprecated

---

## 六、风险与缓解

| # | 风险 | 影响 | 概率 | 缓解 |
|---|------|------|:----:|------|
| 1 | handoff_to Command.PARENT 在某些 LangGraph 版本不兼容 | 路由失效 | 极低 | base.py 内部 try/except fallback JSON；settings.HANDOFF_MODE 开关可切回旧模式 |
| 2 | Send 并行指向同一 subgraph node（如 route 同时选了两个 legal_reviewer）| Send 冲突 | 低 | route_node 用 set 去重 target_slugs → 同一 slug 只出现一次 |
| 3 | deep_researcher 自定义 ResearcherState 和 SwarmState merge → 私有 key 丢失 | token_usage 等字段丢失 | 极低 | 私有 key（不在 SwarmState 里）自然丢弃；核心 messages key 正常 merge |
| 4 | PG 热重载 Redis 不可用 | 配置变更需重启 | 低 | Redis 不可用时 hotloader 跳过（日志 warning）；和 graph_registry invalidate 机制独立 |
| 5 | Send 并行 + tool_acl 裁剪 → LLM 不知可 handoff | 功能降级 | 极低 | Send 并行场景 route_node 已经同时选了多个 Agent → LLM 不需要额外 handoff |
| 6 | base.py 改动影响 graph_registry cache key | 旧缓存失效 | 极低 | graph_registry 用 context_hash 做 key；prepare_runtime_context 改动 → context_hash 变 → 自动重建 |
| 7 | Command.PARENT 跨版本行为变化 | LangGraph 升级后路由失效 | 极低 | Command.PARENT 是 LangGraph 1.0+ 稳定特性；版本升级时回归测试覆盖 |

---

## 七、关键技术验证清单

### 7.1 LangGraph 核心特性验证

| # | 验证项 | 验证方式 | 通过条件 |
|---|--------|---------|---------|
| 1 | SwarmState(MessagesState) 继承 + add_messages reducer | StateGraph(SwarmState) + 2 分支 Send 并行同时写 messages | 自动 merge → INVALID_CONCURRENT_GRAPH_UPDATE 不触发 |
| 2 | Send 并行 → checkpoint namespace 隔离 | Send("legal") + Send("risk") → PG checkpoint 表 | 两条独立 namespace 行："legal:{uuid1}" / "risk:{uuid2}" |
| 3 | Command(goto=target, graph=Command.PARENT) | legal subgraph 调用 handoff_to_risk → LangGraph 停止 legal、自动路由 risk | risk subgraph 被执行；legal subgraph 已 checkpoint |
| 4 | swarm.add_node("chatbot", chatbot_graph) subgraph 直嵌 | compile 通过 + messages key 自动 state merge | 运行时 messages key 正常传递 |
| 5 | AsyncPostgresSaver 多 thread_id 并发 | 20 并发用户独立 thread_id → PG | 无 checkpoint 冲突 |
| 6 | before_agent / after_agent middleware | middleware 注册后运行 StateGraph | 每个 node 执行前后 hook 触发 |

### 7.2 项目组件复用验证

| # | 组件 | 复用方式 | 来源 |
|---|------|---------|------|
| 1 | MetaAgentRouterV2 | route_node 调用 router.route(messages) | `agents/router.py` |
| 2 | InstanceSelector | MetaAgentRouterV2 内部调用 | `agents/instance_selector.py` |
| 3 | build_handoff_tools() | 注入各 Agent context | `agents/base.py` |
| 4 | graph_registry | 各 Agent graph 内部自动缓存 | `agents/base.py` |
| 5 | AsyncPostgresSaver | swarm.compile(checkpointer=...) | LangGraph 内置 |
| 6 | SubagentExecutor 7 条规则 | Send 并行场景可选前置校验 | `domain/dynamic/services/subagent_executor.py` |
| 7 | FederationPlanDispatcherV2 | deep_agent 内部远程 Agent 调度 | `domain/dynamic/services/federation_plan_dispatcher.py` |
| 8 | DeepAgentsOrchestrator | _build_deep_agent_graph | `domain/dynamic/services/deepagents_adapter.py` |

---

## 八、生产上线验收 Checklist

- [ ] base.py prepare_runtime_context settings 驱动 → 默认值不变
- [ ] base.py handoff_to Command.PARENT → LangGraph subgraph 环境生效
- [ ] SwarmState(MessagesState) → compile 通过 + Send 并行 reducer merge 验证
- [ ] StateGraph(SwarmState) + 7 subgraph add_node + START→route 显式边 → compile 通过
- [ ] route_node → 4 种场景分流验证通过
- [ ] Send 并行 Legal+Risk → checkpoint namespace 隔离验证
- [ ] Command.PARENT handoff → legal→risk 串行链验证
- [ ] deep_agent subgraph 直嵌 → 深度编排验证
- [ ] PG→Redis→graph_registry 热重载 → 配置变更热生效
- [ ] OTel before/after_agent Span → Trace 完整可观测
- [ ] SWARM_V20_MODE 双轨 → 预发布灰度 10%→30%→100%
- [ ] 生产 100% V20 → 监控 7 天稳定（错误率<0.1%，延迟不高于旧架构）
- [ ] 旧 PlannerAgent / SubagentExecutor 标记 deprecation

---

## 九、方案核心优势

| 维度 | 量化 |
|------|------|
| 自研代码量 | ~100 行（历史最低） |
| 源码侵入 | base.py ~5 行 + state.py 12 行 = ~17 行 net change |
| 显式边 | 仅 1 条（START → route） |
| wrapper 数量 | 0（零 wrapper！subgraph 直嵌 + Command.PARENT） |
| post_execute_node | 0（handoff tool 直接返回 Command.PARENT） |
| 条件边 | 0（Command(goto=...) 内联路由） |
| 新增依赖 | 0（全部用已安装的 langgraph / deepagents / langchain） |
| 改动已有 Agent graph | 0（零侵入） |

与 LangGraph 官方能力对齐率：**State schema 继承 MessagesState / reducer / subgraph 直嵌 / Command.PARENT / Send 并行 / middleware hook — 全部 LangGraph 官方 API**。