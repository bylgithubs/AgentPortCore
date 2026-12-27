# 记忆系统 — 六层认知记忆架构

> AgentPortCore 为每个 Agent 提供**六层认知记忆**（Core / Semantic / Episodic / Procedural / Session / Working），由 `CognitiveMemoryOrchestrator` 统一协调读写，按 Agent 角色差异化配置可访问的记忆层与读写策略，并配套蒸馏、去重、质量评分、投毒防护、审计等安全与质量组件。记忆检索与知识库共享同一 ParadeDB 向量底座。

## 文档位置

- 本文件：`docs/MEMORY.md` — 记忆系统完整技术文档
- 顶层导航：[README.md](../README.md) · [ARCHITECTURE.md](./ARCHITECTURE.md) · [KNOWLEDGE.md](./KNOWLEDGE.md)（共享向量底座）

---

## 1. 六层记忆模型

```
┌──────────────────────────────────────────────────────────────────┐
│  优先级高 / 容量小 / 变更慢  ◄─────────────────►  优先级低 / 容量大 / 变更快 │
│                                                                  │
│  ① Core 核心记忆      不可变、最高优先级，注入 system prompt        │
│  ② Semantic 语义记忆  事实 / 偏好 / 约束（带有效期 + confidence）    │
│  ③ Episodic 情景记忆  过往任务事件（诉求 + 过程 + 结果）             │
│  ④ Procedural 程序记忆 可复用执行套路（trigger → steps）            │
│  ⑤ Session 会话记忆   会话摘要 + 近期消息 + 摘要树节点（短期）        │
│  ⑥ Working 工作记忆   当前任务的检索片段组装（运行时瞬时）           │
└──────────────────────────────────────────────────────────────────┘
```

| 层 | 存储 | 内容 | 生命周期 | 访问方式 |
|----|------|------|---------|---------|
| **Core** | `SemanticMemoryStore`（标记 `core_priority`） | 不可变核心事实/约束 | 长期，管理台维护 | 注入 system prompt（`get_core_memory`） |
| **Semantic** | `SemanticMemoryStore` | 事实、偏好、约束，带 `expires_at` 与 `confidence` | 长期（可过期） | 向量检索召回 |
| **Episodic** | `EpisodicMemoryStore` | 任务事件：诉求 + 过程 + 结果 | 长期 | 向量检索召回 |
| **Procedural** | `ProceduralMemoryStore` | 可复用套路：trigger → steps | 长期 | 向量检索召回 |
| **Session** | `SessionMemoryService` | 会话根摘要 + 近期消息 + 摘要树节点 | 单次会话 | 按 `conversation_thread_id` 取；有 query 时对摘要节点向量召回 top_k |
| **Working** | `WorkingMemory` / `WorkingMemoryAssembler` | 当前任务组装后的上下文片段 | 运行时瞬时 | `build_context` 生成 |

> Agent 侧提示（`AGENT_MEMORY_POLICY_HINT`）面向 LLM 暴露四类可读写记忆：semantic / episodic / procedural / core；session 与 working 由编排器自动管理，不直接暴露给 LLM 写入。

---

## 2. 协调器（CognitiveMemoryOrchestrator）

`orchestrator.py`，全局单例 `cognitive_orchestrator`，是记忆系统的唯一入口。`port_adapter.py::MemoryOrchestrationAdapter` 作为 `MemoryOrchestrationPort` 的默认实现，委托给该单例，从而让编排层通过端口契约访问记忆（符合架构铁律，不直接 import 内部 service）。

### 2.1 API 两套

| 新 API（文档规范） | 用途 |
|-------------------|------|
| `get_core_memory(agent_slug)` | 取 Core Memory，注入 system prompt |
| `build_context(agent_slug, query, thread_id, plan, uid)` | 构建 WorkingMemory 上下文 |
| `active_search(query, ...)` | 主动检索记忆 |
| `active_update_memory(...)` | 主动写入记忆 |
| `consolidate_after_run(...)` | Run 结束后巩固（蒸馏/归档） |

| 兼容 API（旧调用方） | 用途 |
|---------------------|------|
| `pre_run_boost` | Run 前增强 |
| `post_run_consolidation` | Run 后巩固 |
| `store_memory` | 直接存记忆 |

### 2.2 按 Agent 角色差异化策略（AGENT_MEMORY_POLICY）

不同角色的 Agent 可访问的记忆层不同（`orchestrator.py::AGENT_MEMORY_POLICY`）：

| Agent 角色 | 可访问层 |
|-----------|---------|
| `default` | session + semantic |
| `planner` | session + procedural + semantic |
| `executor` | session + procedural |
| `coder` | session + episodic + procedural |
| `analyst` | session + semantic + episodic |

`build_context` 按 `agent_slug` 取策略：对策略中的 `semantic/episodic/procedural` 调 `HybridRetriever.retrieve` 召回，对 `session` 调 `build_session_context` 取会话根摘要、近期消息与摘要树节点（有 query 时对摘要节点做向量召回 top_k，无 query 时返回全量节点；向量召回为空时回退全量），最终组装为 `WorkingMemory`。摘要树节点在组装优先级中位于 `recent_message` 之后、`recalled_fragment` 之前。

总开关：`cognitive_memory_enabled`（关则 `build_context` 返回空 WorkingMemory）；Core 层另有 `memory_core_enabled` / `memory_core_max_entries`。

---

## 3. 检索（HybridRetriever）

`retrieval.py::HybridRetriever`：跨 semantic / episodic / procedural 多层混合检索，返回 `RetrievalResult`（含 `memory_type` / `score`）。向量检索与知识库共享 ParadeDB pgvector 底座（见 [KNOWLEDGE.md](./KNOWLEDGE.md)），召回量由 `memory_retrieval_final_top_k` 控制。

---

## 4. 质量与安全横切组件

记忆写入不直接落库，先经过质量与安全流水线：

| 组件 | 文件 | 职责 |
|------|------|------|
| **投毒防护** | `poisoning_guard.py`（`PoisoningCheckResult`） | 写入前检测可疑内容（提示注入、越权指令等），拦截后不写入 |
| **去重** | `dedup_service.py`（`MemoryDedupService`） | 按相似度/哈希去重，避免记忆膨胀与冲突 |
| **质量评分** | `quality_service.py`（`MemoryQualityService`） | 对记忆条目打分（真实性、相关性、confidence），低质量降级或剔除 |
| **蒸馏** | `distiller.py`（`MemoryDistiller`） | Run 结束后对多条情景记忆蒸馏压缩为高密度语义记忆（`consolidate_after_run`） |
| **批判** | `critic.py`（`MemoryCritic`） | 对记忆内容做一致性/冲突批判 |
| **审计** | `audit_service.py`（`MemoryAuditService`） | 记忆读写留痕，支持时间旅行回溯 |
| **维护** | `maintenance.py` | 过期记忆清理（`expires_at`）、索引维护 |

### 写入约束（提示词硬约束）

- 不得写入密码、密钥、个人敏感信息
- 不得写入与当前任务无关的内容
- 不确定真实性时 `confidence < 0.5`

---

## 5. Agent 可调用记忆工具（tools.py）

Agent runtime 暴露四个记忆工具（受权限系统约束）：

| 工具 | 用途 |
|------|------|
| `MemorySearchTool` | 检索个人/会话/Agent 记忆 |
| `MemoryUpdateTool` | 写入/更新记忆（经投毒防护 + 质量评分） |
| `MemoryTimeTravelTool` | 时间旅行：回溯历史记忆状态 |
| `MemoryDiffTool` | 对比记忆版本差异 |

---

## 6. 工作记忆检查点

`checkpoint_service.py::WorkingMemoryCheckpointService`：WorkingMemory 可持久化为检查点，配合编排层的 LangGraph checkpoint / 时间旅行（`orchestrator/time_travel.py`）实现中断恢复与回溯。

---

## 7. 架构树形图

```
记忆系统（六层认知记忆）
│
├── 端口与入口
│   ├── domain/ports（MemoryOrchestrationPort）—— 编排层唯一契约
│   └── agents/memory/port_adapter.py :: MemoryOrchestrationAdapter
│         └── 委托 ──► orchestrator.py :: cognitive_orchestrator（单例）
│
├── CognitiveMemoryOrchestrator（统一协调器）
│   ├── 新 API：get_core_memory / build_context / active_search
│   │          active_update_memory / consolidate_after_run
│   ├── 兼容 API：pre_run_boost / post_run_consolidation / store_memory
│   └── AGENT_MEMORY_POLICY（按 agent_slug 差异化可访问层）
│         default / planner / executor / coder / analyst
│
├── 六层存储
│   ├── ① Core 核心记忆      semantic_store.py :: SemanticMemoryStore.get_core_memory
│   ├── ② Semantic 语义记忆  semantic_store.py :: SemanticMemoryStore（expires_at/confidence）
│   ├── ③ Episodic 情景记忆  episodic_store.py :: EpisodicMemoryStore
│   ├── ④ Procedural 程序记忆 procedural_store.py :: ProceduralMemoryStore
│   ├── ⑤ Session 会话记忆   session_memory.py :: SessionMemoryService（摘要+近期消息）
│   └── ⑥ Working 工作记忆   working_memory.py :: WorkingMemory + WorkingMemoryAssembler
│
├── 检索
│   └── retrieval.py :: HybridRetriever（跨层混合检索，共享 ParadeDB pgvector）
│         └── RetrievalResult（memory_type / score）
│
├── 质量与安全流水线（写入前/巩固时）
│   ├── poisoning_guard.py   投毒防护（PoisoningCheckResult）
│   ├── dedup_service.py     去重（MemoryDedupService）
│   ├── quality_service.py   质量评分（MemoryQualityService）
│   ├── distiller.py         蒸馏（MemoryDistiller，情景→语义）
│   ├── critic.py            批判（MemoryCritic）
│   └── audit_service.py     审计（MemoryAuditService）
│
├── 工具（Agent 可调用，受权限约束）tools.py
│   ├── MemorySearchTool
│   ├── MemoryUpdateTool
│   ├── MemoryTimeTravelTool
│   └── MemoryDiffTool
│
└── 横切
    ├── checkpoint_service.py  WorkingMemoryCheckpointService（检查点）
    └── maintenance.py         过期清理 / 索引维护
```