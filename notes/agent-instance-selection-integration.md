# 实施方案：前端骨架下拉框 → 实例下拉框 + 自动路由 fallback

> 定位：前端 Agent 选择机制重构 + 后端 Instance 层接入 Run 链路
> 状态：✅ 方案已定稿，待实施
> 场景：Chat.vue 当前选择骨架 slug 字符串，无法利用后端已实现的 AgentConfigInstance 层（配置覆盖、共享、版本、默认标记）

---

## 一、问题背景

### 1.1 后端现状

AgentPortCore 后端已实现骨架-实例-运行三层分离模型：

| 层 | 实体 | 标识 | 物理载体 |
|---|---|---|---|
| **骨架** Manifest | `AgentManifest` | `slug` | Python 类 + `agent_manifests` 表 |
| **实例** Instance | `AgentConfigInstance` | `instance_id`（UUID） | `agent_config_instances` 表 |
| **运行** Run | `AgentRun` | `id`（hex） | `agent_runs` 表 |

AgentConfigInstance 已具备完整的 ACL 可见性机制（`check_visible()`、`list_visible()`）和独立 API（`/v1/agent-configs`）。

### 1.2 Run 创建链路的核心缺口

当前 `run_service.create_chat_run` 的签名：

```python
async def create_chat_run(*, uid: str, agent_slug: str, ...) -> CreateRunResult:
```

**完全没有 instance_id 参数**。整个链路（Router → Service → Run）不经过 AgentConfigInstance 层，每个用户都是裸用骨架默认值。

### 1.3 前端下拉框的问题

`Chat.vue` 当前做法：

```typescript
const agentSlug = ref('ChatbotAgent')                     // 只存 slug 字符串
const availableAgents = ref<string[]>([])                  // string[]

async function loadAgents() {
  const resp = await engineApi.listAgents()               // GET /v1/agents → 骨架列表
  availableAgents.value = resp.agents.map(a => a.agent_slug)
}
```

下拉框显示的就是 slug 字符串本身。系统只注册了 `ChatbotAgent` 和 `SubAgent` 两个骨架，SubAgent 不该给用户选。用户实际上只有 1 个选项——下拉框几乎无意义。

---

## 二、方案：实例下拉框 + 自动路由 fallback

### 2.1 三路分发逻辑

```
前端 sendMessage() 构造 req：
├─ 有 selectedInstanceId → req.instance_id = "..."     ← 路径 C：指定实例
└─ 没有 → 不传 instance_id 也不传 agent_slug          ← 路径 A：让后端自动路由

后端 router.create_run 三路分发：
┌─ 路径 C: instance_id 存在
│   → 直接传给 service，resolve 实例 → 拿到 manifest_slug + 合并后 context
├─ 路径 B: agent_slug 存在但骨架未启用
│   → meta_router 兜底自动路由
└─ 路径 A: 两者都没给
    → meta_router.route(text, agent_registry) → decision.primary_agent
    → 兜底到 "ChatbotAgent"
```

### 2.2 改造后的运行链路

```
前端 Chat.vue
  │ 发送 { instance_id: "a1b2c3d4...", message: "..." }
  ▼
POST /v1/runs  (routers/core.py)
  │
  │  ┌─ instance_id 路径，直接透传给 service ─┐
  ▼                                          │
run_service.create_chat_run(..., instance_id)│
  │                                          │
  │  _resolve_instance_context():            │
  │    ① instance_port.get("a1b2...")        │
  │       → AgentConfigInstance {            │
  │           manifest_slug: "DeepResearcherAgent",
  │           config_overrides: {temperature: 0.4,
  │             system_prompt: "法务部专属..."},
  │           share_policy: PRIVATE,
  │           owner_user_id: "alice"          │
  │         }                                 │
  │                                           │
  │    ② context_registry.resolve(instance)  │
  │       → BaseContext.merge_overrides(      │
  │           manifest.default_config)        │
  │         .merge_overrides(                 │
  │           instance.config_overrides)      │
  │       → 三层合并 → merged_context         │
  │                                           │
  │    返回 (manifest_slug, instance_id, merged_context)
  ▼
run_dict 增加:
  instance_id: "a1b2c3d4..."
  input_payload.agent_context: merged_context
  agent_slug: "DeepResearcherAgent"
  ▼
scheduler → executor → agent_registry.get_agent(slug)
  → BaseAgent._build_graph(context=merged_context)
  → GraphRegistry.compute_key(slug + context_hash)
  → LangGraph 执行
```

---

## 三、具体改动清单（11 处）

### 3.1 后端改动（5 处）

#### #1 — DB Migration：AgentRun 加 instance_id

```sql
ALTER TABLE agent_runs ADD COLUMN instance_id UUID NULL;
CREATE INDEX IF NOT EXISTS ix_agent_runs_instance_id ON agent_runs(instance_id);
```

#### #2 — models.py：AgentRun 模型

**文件**: `engine/src/agentportcore/engine/infrastructure/postgres/models.py`

**改动**: 在 `agent_slug` 列之后新增 `instance_id` 列

```python
agent_slug = Column(String(64), index=True, nullable=False)
instance_id = Column(String(36), index=True, nullable=True,
                     comment="AgentConfigInstance ID (Run 通过哪个实例创建)")
project_id = Column(Integer, index=True, nullable=True)
```

#### #3 — run_schemas.py：CreateRunRequest

**文件**: `engine/src/agentportcore/engine/server/schemas/run_schemas.py`

**改动**:

- 新增 `instance_id: str | None = None`（优先）
- `agent_slug: str | None = None`（降为可选，instance_id 未指定时使用）
- 注释说明三者优先级

```python
class CreateRunRequest(BaseModel):
    uid: str = Field(default="default-user")
    instance_id: str | None = Field(
        default=None,
        description="AgentConfigInstance ID（优先）。指定后 resolve 出 manifest_slug + 合并 config",
    )
    agent_slug: str | None = Field(
        default=None,
        description="骨架 Manifest slug（instance_id 未指定或自动路由 fallback 时使用）",
    )
    message: str | list[_MultimodalContentBlock] = Field(...)
    content_blocks: list[_MultimodalContentBlock] | None = None
    thread_id: str | None = None
    project_id: int | None = None
    agent_context: dict[str, Any] | None = Field(
        default=None,
        description="可选的额外 context override，会在实例合并后再叠加一层",
    )
    plan_type: Literal["direct", "sequential", "plan_execute", "full_orchestration"] | None = None
    plan_data: dict[str, Any] | None = None
```

#### #4 — run_service.py：新增 resolve + create_chat_run 改造

**文件**: `engine/src/agentportcore/engine/application/use_cases/run_service.py`

**新增函数** `_resolve_instance_context`：

```python
async def _resolve_instance_context(
    instance_id: str | None,
    agent_slug: str | None,
    extra_context: dict | None = None,
) -> tuple[str, str | None, dict]:
    """Resolve instance → (manifest_slug, instance_id, merged_context).

    Resolution order:
    1. instance_id 存在且能查到实例 → 用实例的 manifest_slug + 合并 config
    2. agent_slug 存在 → 直接用骨架 slug + 骨架 default_config
    3. 都没有 → ChatbotAgent + 空 context（由 router 层决定何时走这里）
    """
    if instance_id is not None:
        from agentportcore.engine.application.deps import get_agent_config_instance_repo
        from agentportcore.engine.application.deps import get_context_registry

        instance_port = get_agent_config_instance_repo()
        instance = await instance_port.get(instance_id)
        if instance is not None:
            manifest_slug = instance.manifest_slug
            context_registry = get_context_registry()
            ctx = await context_registry.resolve(instance)
            merged = ctx.to_dict() if ctx else {}
            if extra_context:
                merged.update(extra_context)
            return manifest_slug, instance_id, merged

    # instance_id 未命中 → fallback 到骨架 slug
    fallback_slug = agent_slug or "ChatbotAgent"
    merged = dict(extra_context) if extra_context else {}
    return fallback_slug, instance_id, merged
```

**改造** `create_chat_run`：

- 签名增加 `instance_id: str | None = None`
- 函数开头调用 `_resolve_instance_context`
- 用 `resolved_slug` / `resolved_instance_id` / `resolved_context` 替换原 `agent_slug` / `agent_context`
- `run_dict` 增加 `"instance_id": resolved_instance_id`

```python
async def create_chat_run(
    *,
    uid: str,
    agent_slug: str | None = None,
    message: str | list[dict],
    content_blocks: list[dict] | None = None,
    thread_id: str | None = None,
    project_id: int | None = None,
    agent_context: dict | None = None,
    plan_type: str | None = None,
    plan_data: dict | None = None,
    instance_id: str | None = None,
) -> CreateRunResult:
    # Step 1: resolve instance → manifest_slug + merged context
    resolved_slug, resolved_instance_id, resolved_context = await _resolve_instance_context(
        instance_id, agent_slug, agent_context
    )

    span = tracer.start_span(
        "create_chat_run",
        attributes={
            "agent_slug": resolved_slug,
            "instance_id": resolved_instance_id or "(none)",
            ...
        },
    )
    # ... 后续逻辑不变，run_dict 里用 resolved_* 变量
    run_dict = {
        "id": run_id,
        "agent_slug": resolved_slug,
        "instance_id": resolved_instance_id,           # ← 新增
        "input_payload": {
            "message": text_message,
            "agent_context": resolved_context,          # ← 已合并的完整 context
            ...
        },
        ...
    }
```

#### #5 — core.py：create_run Router 三路分发

**文件**: `engine/src/agentportcore/engine/server/routers/core.py`

**改动**: 重构 create_run 端点的路由决策逻辑

```python
@router.post("/runs", response_model=CreateRunResponse)
async def create_run(req: CreateRunRequest, request: Request) -> CreateRunResponse:
    from agentportcore.engine.application.use_cases.run_service import extract_text_from_multimodal

    text_for_router = extract_text_from_multimodal(req.message) if isinstance(req.message, list) else (req.message or "")
    has_content = bool(text_for_router) or (isinstance(req.message, list) and len(req.message) > 0) or bool(req.content_blocks)
    if not has_content:
        return _err("MESSAGE_REQUIRED", "message or content_blocks is required", status=400)

    agent_slug_for_service = req.agent_slug

    if req.instance_id is None and not req.agent_slug:
        # 路径 A: 前端完全没指定 → meta_router 自动路由
        agent_list = agent_registry.get_all()
        if agent_list and text_for_router:
            decision = await meta_router.route(text_for_router, agent_list)
            agent_slug_for_service = decision.primary_agent
        else:
            agent_slug_for_service = "ChatbotAgent"
    elif req.instance_id is None and req.agent_slug and not agent_registry.is_enabled(req.agent_slug):
        # 路径 B: 指定了 slug 但骨架未启用 → 自动路由兜底
        agent_list = agent_registry.get_all()
        if agent_list and text_for_router:
            decision = await meta_router.route(text_for_router, agent_list)
            agent_slug_for_service = decision.primary_agent
        else:
            agent_slug_for_service = "ChatbotAgent"
    # 路径 C: instance_id 存在 → 直接传给 service 层 resolve，不走 meta_router

    result = await run_service.create_chat_run(
        uid=req.uid,
        agent_slug=agent_slug_for_service,
        instance_id=req.instance_id,                    # ← 新增
        message=req.message,
        content_blocks=req.content_blocks,
        thread_id=req.thread_id,
        project_id=req.project_id,
        agent_context=req.agent_context,
        plan_type=req.plan_type,
        plan_data=req.plan_data,
    )
    metrics.incr("runs_created", labels={
        "agent": agent_slug_for_service,
        "via": "instance" if req.instance_id
            else "auto_route" if not req.agent_slug
            else "slug_override",
    })
    return CreateRunResponse(run_id=result.run_id, thread_id=result.thread_id, created=result.created)
```

#### #5.1 — agent_config.py：list-visible 增强

**文件**: `engine/src/agentportcore/engine/server/routers/agent_config.py`

**改动**: list-visible 返回更多展示字段 + 排序 + 过滤 is_subagent

```python
@router.post("/agent-configs/list-visible")
async def list_visible(req: VisibleListRequest) -> list[dict[str, Any]]:
    from agentportcore.engine.domain.entities.share import ShareScope

    instances = await _svc().list_visible(req.tenant_id, req.user_id, req.department_id)

    # 过滤掉 is_subagent 的实例
    instances = [i for i in instances if not i.is_subagent]

    # 按优先级排序：is_default → owner_user_id 匹配 → share_policy.scope 粒度
    def _sort_key(i) -> tuple:
        scope_priority = {
            ShareScope.PRIVATE: 0,
            ShareScope.DEPARTMENT: 1,
            ShareScope.TENANT: 2,
            ShareScope.PUBLIC: 3,
        }
        return (
            0 if i.is_default else 1,
            0 if i.owner_user_id == req.user_id else 1,
            scope_priority.get(i.share_policy.scope, 4),
        )
    instances.sort(key=_sort_key)

    return [
        {
            "instance_id": str(i.instance_id),
            "manifest_slug": i.manifest_slug,
            "version": i.version,
            "description": i.description,
            "icon_url": i.icon_url,
            "is_default": i.is_default,
            "is_owner": i.owner_user_id == req.user_id,
            "share_scope": i.share_policy.scope.value,
            "is_subagent": i.is_subagent,
            "manifest_name": i.manifest_slug,
        }
        for i in instances
    ]
```

---

### 3.2 前端改动（3 个文件）

#### #6 — types/index.ts：类型定义

**文件**: `frontend/packages/shared-lib/src/types/index.ts`

**新增 AgentConfigInstance 类型** + RunRequest 改字段：

```typescript
export interface AgentConfigInstance {
  instance_id: string
  manifest_slug: string
  version: string
  description: string
  icon_url: string
  is_default: boolean
  is_owner: boolean
  share_scope: 'private' | 'department' | 'tenant' | 'public'
  is_subagent: boolean
  manifest_name: string
}

export interface RunRequest {
  conversation_thread_id?: string
  uid: string
  instance_id?: string | null                // ← 新增，优先
  agent_slug?: string | null                 // ← 降为可选
  input?: Record<string, any>
  message?: string | Array<Record<string, any>>
  content_blocks?: Array<Record<string, any>> | null
  thread_id?: string | null
  agent_context?: Record<string, any> | null
  project_id?: number | null
  runtime_scope_id?: string | null
  max_retries?: number | null
  parent_run_id?: string | null
  parent_thread_id?: string | null
}
```

#### #7 — engineClient.ts：新增实例 API

**文件**: `frontend/packages/shared-lib/src/api/engineClient.ts`

```typescript
// ── AgentConfigInstance 相关 ──
listVisibleAgentInstances: (tenantId: string, userId: string, departmentId = '') =>
  engineClient
    .post<any[]>('/v1/agent-configs/list-visible', {
      tenant_id: tenantId,
      user_id: userId,
      department_id: departmentId,
    })
    .then(r => r.data),

getAgentInstance: (instanceId: string) =>
  engineClient.get<any>(`/v1/agent-configs/${instanceId}`).then(r => r.data),

resolveAgentInstanceContext: (instanceId: string) =>
  engineClient.post<any>(`/v1/agent-configs/${instanceId}/resolve-context`, null).then(r => r.data),
```

#### #8 — Chat.vue：核心改造

**文件**: `frontend/apps/product-a/src/views/Chat.vue`

##### 8.1 Script 部分

```typescript
// 引入新类型
import type { KnowledgeBase, AgentConfigInstance } from '@agentportcore/shared-lib'

// ── 变量重构 ──
// 旧: const agentSlug = ref('ChatbotAgent')
// 旧: const availableAgents = ref<string[]>([])

// 新:
const selectedInstanceId = ref<string | null>(null)
const agentInstances = ref<AgentConfigInstance[]>([])
const autoRouteFallback = computed(() => agentInstances.value.length === 0)

// 新增上下文
const tenantId = ref('default-tenant')

// 展示名（空状态、输入框显示用）
const displayAgentName = computed(() => {
  if (selectedInstanceId.value) {
    const inst = agentInstances.value.find(i => i.instance_id === selectedInstanceId.value)
    if (inst) return inst.description || inst.manifest_slug
  }
  return 'AI 助手（智能匹配）'
})
```

##### 8.2 loadAgents → loadAgentInstances

```typescript
// 旧:
async function loadAgents() {
  const resp = await engineApi.listAgents()
  availableAgents.value = resp.agents.map(a => a.agent_slug)
  if (!availableAgents.value.includes(agentSlug.value)) {
    agentSlug.value = availableAgents.value[0]
  }
}

// 新:
async function loadAgentInstances() {
  try {
    const instances = await engineApi.listVisibleAgentInstances(tenantId.value, uid.value)
    // 过滤掉 is_subagent 的实例（不该给前端选）
    agentInstances.value = instances.filter(i => !i.is_subagent)

    // 选中优先级：之前选中的 → is_default → 第一个
    if (selectedInstanceId.value &&
        agentInstances.value.some(i => i.instance_id === selectedInstanceId.value)) {
      // 保持用户之前的选择
    } else {
      const defaultInst = agentInstances.value.find(i => i.is_default)
      selectedInstanceId.value = defaultInst?.instance_id
        ?? agentInstances.value[0]?.instance_id
        ?? null
    }
  } catch {
    // 后端未注册任何实例或接口异常 → 完全依赖自动路由
    agentInstances.value = []
    selectedInstanceId.value = null
  }
}
```

##### 8.3 watch 从 agentSlug 改为 selectedInstanceId

```typescript
// 旧: watch(agentSlug, ...)
// 新:
watch(selectedInstanceId, () => {
  if (messages.value.length > 0) {
    regenerateThread()
  }
})
```

##### 8.4 sendMessage 构造 req

```typescript
// 旧:
const req: any = {
  agent_slug: agentSlug.value,
  thread_id: threadId.value,
  uid: uid.value,
  message: kbContext + (text || '请分析附件内容'),
}

// 新:
const req: any = {
  thread_id: threadId.value,
  uid: uid.value,
  message: kbContext + (text || '请分析附件内容'),
}
// 有实例就传 instance_id；没有 → 完全不传，让后端 meta_router 自动路由
if (selectedInstanceId.value) {
  req.instance_id = selectedInstanceId.value
}
```

##### 8.5 onMounted 改调用

```typescript
// 旧: await loadAgents()
// 新:
await loadAgentInstances()
```

##### 8.6 Template 部分

```html
<!-- 空状态：显示 displayAgentName -->
<!-- 旧: <div class="empty-title">我是 {{ agentSlug }} 助手</div> -->
<!-- 新: -->
<div class="empty-title">我是 {{ displayAgentName }} 助手</div>

<!-- 骨架下拉框 → 实例下拉框 + 自动路由提示 -->
<!-- 旧: -->
<el-select v-model="agentSlug" size="small" style="width: 160px">
  <el-option v-for="a in availableAgents" :key="a" :label="a" :value="a" />
</el-select>

<!-- 新: -->
<el-select
  v-if="agentInstances.length > 0"
  v-model="selectedInstanceId"
  size="small"
  style="width: 200px"
  placeholder="选择 Agent"
>
  <template #prefix>
    <el-icon><Cpu /></el-icon>
  </template>
  <el-option
    v-for="inst in agentInstances"
    :key="inst.instance_id"
    :value="inst.instance_id"
  >
    <div class="agent-option">
      <span class="agent-label">{{ inst.description || inst.manifest_slug }}</span>
      <span class="agent-badges">
        <el-tag v-if="inst.is_default" size="small" type="success">默认</el-tag>
        <el-tag v-if="inst.is_owner" size="small" type="info">我的</el-tag>
        <el-tag v-else-if="inst.share_scope !== 'private'" size="small" type="warning">
          共享·{{ inst.share_scope }}
        </el-tag>
      </span>
    </div>
  </el-option>
</el-select>
<!-- 无可用实例时：自动路由提示 -->
<div v-else class="auto-route-hint"
     title="无可用 Agent 实例，后端将根据消息语义自动匹配">
  <el-icon><Cpu /></el-icon>
  <span>智能匹配</span>
</div>
```

##### 8.7 CSS 补充

```scss
.chat-input-area .input-toolbar {
  .agent-option {
    display: flex; justify-content: space-between; align-items: center;
    width: 100%; gap: 8px;
    .agent-label { font-size: 13px; }
    .agent-badges { display: flex; gap: 4px; }
  }

  .auto-route-hint {
    display: inline-flex; align-items: center; gap: 4px;
    padding: 0 10px; height: 32px; border-radius: 4px;
    font-size: 12px; color: #909399;
    background: #f4f4f5; border: 1px dashed #dcdfe6;
  }
}
```

---

## 四、新增骨架 + 实例的完整流程

### 4.1 新增骨架（开发者，写代码）

```python
# 步骤 1: 定义骨架的配置 Schema
class ResearcherContext(BaseContext):
    max_depth: int = 4
    search_strategy: str = "iterative"
    temperature: float = 0.7
    system_prompt: str = "你是一个专业的深度研究员..."
    tools: list[str] = ["kb_search", "web_fetch", "python_code_interpreter"]

# 步骤 2: 骨架实现
class DeepResearcherAgent(BaseAgent):
    name = "深度研究编排器"
    description = "多步 plan-search-analyze 的深度研究 Agent"
    capabilities = ["research", "web_search", "synthesis", "kb_query"]
    is_subagent_capable = True

    async def _build_graph(self, context: dict) -> Any:
        # 用 context（已合并配置）构建 LangGraph
        graph = StateGraph(ResearchState)
        graph.add_node("plan", plan_node)
        graph.add_node("search", search_node)
        # ... edges, compile ...
        return graph.compile()

# 步骤 3: 注册
agent_registry.register(DeepResearcherAgent, agent_id="DeepResearcherAgent")
```

骨架注册后，`meta_router` 会自动识别其 capabilities，参与自动路由匹配。

### 4.2 为租户创建实例（API / 前端）

```bash
# 租户 A：法务部专属研究员
curl -X POST http://localhost:8000/v1/agent-configs \
  -H 'Content-Type: application/json' \
  -d '{
    "manifest_slug": "DeepResearcherAgent",
    "tenant_id": "corp_a_legal",
    "owner_user_id": "alice",
    "config_overrides": {
      "temperature": 0.4,
      "system_prompt": "你是法务部专属研究员...",
      "knowledge_bases": ["legal_v1", "compliance_cases"]
    },
    "share_scope": "private",
    "description": "法务部专属深度研究员",
    "is_default": true
  }'
# → { instance_id: "a1b2c3d4...", version: "1.0.0" }

# 租户 A：公司共享深度研究员
curl -X POST http://localhost:8000/v1/agent-configs \
  -d '{
    "manifest_slug": "DeepResearcherAgent",
    "tenant_id": "corp_a",
    "owner_user_id": "admin",
    "config_overrides": {
      "temperature": 0.7,
      "knowledge_bases": ["corp_internal", "industry_news"]
    },
    "share_scope": "tenant",
    "description": "公司通用深度研究员"
  }'
```

### 4.3 前端 zero-config 生效

```
alice 打开 Chat.vue → POST /v1/agent-configs/list-visible
  → [ { instance_id: "a1b2...", description: "法务部专属深度研究员", is_owner: true, is_default: true },
      { instance_id: "f7e8...", description: "公司通用深度研究员", is_owner: false, share_scope: "tenant" } ]

下拉框自动渲染 → 默认选中 "法务部专属"
alice 发送消息 → resolve → 拿到 temperature=0.4 的 context
  → 注入 DeepResearcherAgent 的 LangGraph
```

### 4.4 只注册骨架不创建实例

```
开发者注册 DeepResearcherAgent 骨架，但还没给任何租户创建实例
→ list-visible 返回空
→ 前端显示 "智能匹配"
→ 后端 meta_router 根据用户输入自动匹配到 DeepResearcherAgent
  → 骨架 default_config 直接生效（context 无额外覆盖）
```

---

## 五、新增骨架 vs 新增实例的判断标准

### 5.1 应新建骨架（Manifest）的场景

| 判断依据 | 例子 |
|---|---|
| LangGraph 执行逻辑不同 | 深度研究（plan→search→analyze DAG）vs 法律专家（法条→司法解释→合规） |
| capabilities 列表不同 | 深度研究有 `research/web_search/synthesis`；法律专家有 `legal_reasoning/compliance_check` |
| 依赖的知识库/工具不同 | 法律专家依赖 `legal_db_v1`，ERP 专家依赖 `erp_schema` + 数据库查询工具 |
| 配置 Schema 不同 | 深度研究要 max_depth、search_strategy；法律专家要 jurisdiction、contract_type |

### 5.2 应新建实例（Instance）的场景

| 判断依据 | 例子 |
|---|---|
| 同一个骨架，不同用户/租户 | DeepResearcherAgent（租户A）vs DeepResearcherAgent（租户B） |
| 同一个骨架，不同配置覆盖 | 温度、prompt、知识库绑定不同 |
| 同一个骨架，不同共享策略 | 私人 / 部门共享 / 租户共享 |

### 5.3 快速判断口诀

```
逻辑能力变了    → 新建骨架（改代码）
只是配置不同    → 新建实例（调 API）
```

---

## 六、实施顺序

### Phase 1 — 后端核心

```
□ DB migration: ALTER TABLE agent_runs ADD COLUMN instance_id
□ models.py: AgentRun 加 instance_id
□ run_schemas.py: CreateRunRequest 加 instance_id，agent_slug 降可选
□ run_service.py: _resolve_instance_context() + create_chat_run 改造
□ core.py: create_run 三路分发
□ 单元测试：覆盖 instance_id / 自动路由 / slug fallback 三条路径
```

### Phase 2 — 前端适配

```
□ types/index.ts: RunRequest + AgentConfigInstance
□ engineClient.ts: 实例 API
□ Chat.vue: 下拉框改造 + sendMessage 改传参
□ 端到端测试：手动选实例 / 无实例自动路由 / 实例删除后自动降级
```

### Phase 3 — 运营准备

```
□ 在各租户为 ChatbotAgent 创建默认实例（保证 list-visible 非空）
□ 新骨架上线时同步创建对应实例
□ 前端 Console（未来）开放"创建 Agent 实例"管理界面
```

---

## 七、向后兼容保证

| 调用方 | 现状 | 改造后 | 是否兼容 |
|---|---|---|---|
| Chat.vue | 传 `agent_slug: "ChatbotAgent"` | 传 `instance_id` 或不传 | ✅ |
| CLI | 传 `agent_slug: "xxx"` | 仍可传 | ✅ 路径 B 覆盖 |
| MCP Server | 传 `agent_slug` | 仍可传 | ✅ |
| Federation | 传 `agent_slug` | 仍可传 | ✅ |
| 历史 Run 查看 | Run 表无 instance_id | 新字段 nullable，历史数据为 NULL | ✅ |
---

## 八、实施进展（2026-10-28）

### Phase 1 — 后端 ✅ 完成

| 改动 | 文件 | 状态 |
|---|---|---|
| AgentRun 模型加 instance_id | `infrastructure/postgres/models.py` | ✅ |
| Alembic migration | `migrations/versions/v2w3x4y5z6a7_add_instance_id_to_runs.py` | ✅ |
| CreateRunRequest schema | `server/schemas/run_schemas.py` | ✅ |
| run_service: resolve + create_chat_run | `application/use_cases/run_service.py` | ✅ |
| run_service: create_subagent_run 同步 | `application/use_cases/run_service.py` | ✅ |
| core.py create_run 三路分发 | `server/routers/core.py` | ✅ |
| agent_config list-visible 增强 | `server/routers/agent_config.py` | ✅ |
| 种子数据 | `server/startup/agents.py:_seed_default_instances` | ✅ |

### Phase 2 — 前端 ✅ 完成

| 改动 | 文件 | 状态 |
|---|---|---|
| types 加 AgentConfigInstance | `shared-lib/src/types/index.ts` | ✅ |
| engineClient 加 listVisibleInstances | `shared-lib/src/api/engineClient.ts` | ✅ |
| Chat.vue 实例下拉框改造 | `apps/product-a/src/views/Chat.vue` | ✅ |

### Phase 3 — 运营准备 🔄 进行中

- ✅ 默认 ChatbotAgent 种子数据（startup 自动创建）
- ⏳ admin-console 实例 CRUD 页面（待做）
- ⏳ 后端单元测试（待做）
- ⏳ 全链路验证（待做）

### Phase 3 — 运营准备 ✅ 代码完成，待部署验证

- ✅ 默认 ChatbotAgent 种子数据（startup 自动创建）
- ✅ admin-console 实例 CRUD 页面（views/AgentInstances.vue + 路由 + 侧边栏菜单 + shared-lib API）
- ✅ 后端单元测试（9/9 passed，全量 646 passed）
- ✅ Alembic migration（v2w3x4y5z6a7_add_instance_id_to_runs.py）
- 🔄 全链路部署验证（需 docker-compose up postgres + 执行 migration + 启动前后端）

### 三轮循环实施总结

| 轮次 | 完成项 |
|---|---|
| 第一轮 | 后端 5 文件改造（models/schemas/run_service/core/agent_config）+ 前端 3 文件（types/engineClient/Chat.vue） |
| 第二轮 | #10 接口确认、#1 DB migration、#8 种子数据、#11 subagent_run 同步、#5 auto-route-hint、#3 UUID 类型适配、#9 文档更新 |
| 第三轮 | #6 单元测试 9 passed + 全量 646 passed、#4 admin-console 实例管理页 + shared-lib CRUD API + 路由菜单、OpenAPI/Health 启动验证 |

### 第四轮 — 真实部署 + 端到端验证 ✅ 全部通过

**发现并修复**:
- ✅ `RunServicePort` Protocol 签名未同步（agent_slug 必填→可选、缺 instance_id、缺 agent_context/project_id）

**真实 Postgres 端到端验证**:
- ✅ Alembic `upgrade head` 执行成功 → `instance_id VARCHAR(64) NULL` + `ix_agent_runs_instance_id` 索引真实落库
- ✅ startup `_seed_default_instances` 自动创建 ChatbotAgent 默认实例（`f7f59439-...`）
- ✅ `POST /v1/agent-configs/list-visible` 返回增强字段（description/icon_url/is_default/is_owner/share_scope）
- ✅ 路径 C: `POST /v1/runs` + `instance_id=xxx` → Run 表 `instance_id` 真实写入
- ✅ 路径 A: `POST /v1/runs` 不传 instance_id 也不传 agent_slug → meta_router 自动路由 → Run 表 instance_id 为空
- ✅ 向后兼容: 历史 Run instance_id 为空，新老共存无冲突
- ✅ 向后兼容: a2a.py / mcp_server.py / sdk/client.py / engine_port_adapter.py 所有老调用方继续传 agent_slug，无需改代码

### 最终实施结论

**实施方案文档覆盖的全部 11 个改动点，代码实现 100% 完成并通过真实 Postgres 端到端验证。**
