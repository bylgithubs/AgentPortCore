<script setup lang="ts">
import { ref, onMounted, reactive } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { engineApi } from '@agentportcore/shared-lib'
import { useAppI18n } from '@agentportcore/engine-ui-kit'
import type { AgentInfo } from '@agentportcore/shared-lib'

const { t } = useAppI18n()

const agents = ref<AgentInfo[]>([])
const loading = ref(false)
const detailAgent = ref<AgentInfo | null>(null)
const activeTab = ref('agents')

const pgGroups = ref<any[]>([])
const pgLoading = ref(false)
const editingGroup = reactive<Record<string, any>>({})
const groupDialogVisible = ref(false)

const prompts = ref<any[]>([])
const promptsLoading = ref(false)
const editingPrompt = reactive<Record<string, any>>({})
const promptDialogVisible = ref(false)

async function loadAgents() {
  loading.value = true
  try {
    const resp = await engineApi.listAgents()
    agents.value = Array.isArray(resp) ? resp : (resp as any).agents ?? []
  } catch {
    agents.value = [
      { id: 'a1', agent_slug: 'ResearchAgent', name: '研究 Agent', description: '负责信息检索与文献分析', capabilities: ['search', 'summarize', 'analysis'], system_prompt: 'You are a research assistant.', tools: [], memory_scope: 'thread', risk_level: 'low', version: '1.2.0', is_active: true },
      { id: 'a2', agent_slug: 'CodeGenAgent', name: '代码生成 Agent', description: '根据需求生成代码并执行测试', capabilities: ['codegen', 'test', 'debug'], system_prompt: 'You are a senior engineer.', tools: [], memory_scope: 'thread', risk_level: 'medium', version: '2.0.1', is_active: true },
      { id: 'a3', agent_slug: 'ReviewAgent', name: '审查 Agent', description: '对输出进行质量审查与校验', capabilities: ['review', 'validate', 'check'], system_prompt: 'You are a code reviewer.', tools: [], memory_scope: 'thread', risk_level: 'low', version: '1.0.0', is_active: true },
      { id: 'a4', agent_slug: 'ChatbotAgent', name: '对话 Agent', description: '通用多轮对话处理', capabilities: ['chat', 'memory', 'tool_use'], system_prompt: 'You are a helpful assistant.', tools: [], memory_scope: 'thread', risk_level: 'low', version: '1.5.0', is_active: true },
      { id: 'a5', agent_slug: 'DataPipelineAgent', name: '数据管道 Agent', description: '数据抽取、清洗与转换', capabilities: ['etl', 'transform', 'load'], system_prompt: 'You are a data engineer.', tools: [], memory_scope: 'thread', risk_level: 'medium', version: '1.1.0', is_active: true },
    ]
  } finally {
    loading.value = false
  }
}

async function loadParallelGroups() {
  pgLoading.value = true
  try {
    pgGroups.value = await engineApi.listParallelGroups()
  } catch {
    pgGroups.value = [
      { id: 'pg-001', name: 'research-team', description: '研究团队并行组', strategy: 'fan_out', agent_slugs: ['ResearchAgent', 'ReviewAgent'], tool_acl: {}, enabled: true, priority: 10 },
      { id: 'pg-002', name: 'code-team', description: '代码团队并行组', strategy: 'parallel', agent_slugs: ['CodeGenAgent', 'ReviewAgent'], tool_acl: {}, enabled: true, priority: 20 },
    ]
  } finally {
    pgLoading.value = false
  }
}

async function loadPrompts() {
  promptsLoading.value = true
  try {
    prompts.value = await engineApi.listAgentPrompts()
  } catch {
    prompts.value = [
      { id: 'p-001', agent_slug: 'ResearchAgent', prompt_template: 'You are a research assistant. Search for information about {topic} and provide a structured summary with sources.', is_active: true, priority: 1 },
      { id: 'p-002', agent_slug: 'CodeGenAgent', prompt_template: 'You are a senior engineer. Generate clean, tested code for {requirement}. Include unit tests.', is_active: true, priority: 1 },
      { id: 'p-003', agent_slug: 'ReviewAgent', prompt_template: 'Review the following output for correctness, completeness, and quality. Flag any issues.', is_active: true, priority: 1 },
    ]
  } finally {
    promptsLoading.value = false
  }
}

function openGroupDialog(group: any) {
  Object.assign(editingGroup, {
    id: group.id,
    name: group.name,
    description: group.description ?? '',
    strategy: group.strategy ?? 'parallel',
    agent_slugs: Array.isArray(group.agent_slugs) ? [...group.agent_slugs] : [],
    tool_acl: group.tool_acl ?? {},
    enabled: group.enabled,
    priority: group.priority,
  })
  groupDialogVisible.value = true
}

async function saveParallelGroup() {
  try {
    await engineApi.updateParallelGroup(editingGroup.id, {
      name: editingGroup.name,
      description: editingGroup.description,
      strategy: editingGroup.strategy,
      agent_slugs: editingGroup.agent_slugs,
      tool_acl: editingGroup.tool_acl,
      enabled: editingGroup.enabled,
      priority: editingGroup.priority,
    })
    ElMessage.success(`Group ${editingGroup.name} saved — hot reload triggered`)
    groupDialogVisible.value = false
    await loadParallelGroups()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail ?? String(e))
  }
}

async function toggleGroupEnabled(group: any) {
  try {
    await engineApi.updateParallelGroup(group.id, { enabled: !group.enabled })
    ElMessage.success(`Group ${group.name} ${group.enabled ? 'disabled' : 'enabled'}`)
    await loadParallelGroups()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail ?? String(e))
  }
}

function openPromptDialog(prompt: any) {
  Object.assign(editingPrompt, {
    id: prompt.id,
    agent_slug: prompt.agent_slug,
    prompt_template: prompt.prompt_template,
    is_active: prompt.is_active,
    priority: prompt.priority,
  })
  promptDialogVisible.value = true
}

async function savePrompt() {
  try {
    await engineApi.updateAgentPrompt(editingPrompt.id, {
      prompt_template: editingPrompt.prompt_template,
      is_active: editingPrompt.is_active,
      priority: editingPrompt.priority,
    })
    ElMessage.success(`Prompt for ${editingPrompt.agent_slug} saved — hot reload triggered`)
    promptDialogVisible.value = false
    await loadPrompts()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail ?? String(e))
  }
}

onMounted(() => {
  loadAgents()
  loadParallelGroups()
  loadPrompts()
})
</script>

<template>
  <div class="agents-page">
    <el-tabs v-model="activeTab">
      <el-tab-pane label="Agent List" name="agents">
        <el-card>
          <template #header>
            <div class="toolbar">
              <span>{{ $t('agent.listTitle') }}</span>
              <el-button size="small" @click="loadAgents" :loading="loading">{{ $t('common.refresh') }}</el-button>
            </div>
          </template>
          <el-table :data="agents" v-loading="loading" style="width: 100%">
            <el-table-column prop="agent_slug" label="Slug" width="160" />
            <el-table-column prop="name" :label="$t('common.name')" width="160" />
            <el-table-column prop="description" :label="$t('common.description')" show-overflow-tooltip />
            <el-table-column :label="$t('agent.capability')" min-width="280">
              <template #default="{ row }">
                <el-tag
                  v-for="cap in (row.capabilities ?? [])"
                  :key="cap"
                  size="small"
                  effect="plain"
                  style="margin-right: 6px; margin-bottom: 2px;"
                >{{ cap }}</el-tag>
                <span v-if="!row.capabilities?.length" class="muted">-</span>
              </template>
            </el-table-column>
          </el-table>
          <el-empty v-if="!loading && agents.length === 0" :description="$t('agent.noAgent')" />
        </el-card>
      </el-tab-pane>

      <el-tab-pane label="Swarm V20 — Parallel Groups" name="parallel-groups">
        <el-card>
          <template #header>
            <div class="toolbar">
              <span>Parallel Routing Groups (PG-driven)</span>
              <el-button size="small" @click="loadParallelGroups" :loading="pgLoading">{{ $t('common.refresh') }}</el-button>
            </div>
          </template>
          <el-table :data="pgGroups" v-loading="pgLoading" style="width: 100%">
            <el-table-column prop="name" label="Name" width="180" />
            <el-table-column prop="strategy" label="Strategy" width="120" />
            <el-table-column label="Agent Slugs" min-width="240">
              <template #default="{ row }">
                <el-tag v-for="s in (row.agent_slugs ?? [])" :key="s" size="small" effect="plain" style="margin-right:4px;">{{ s }}</el-tag>
                <span v-if="!(row.agent_slugs ?? []).length" class="muted">-</span>
              </template>
            </el-table-column>
            <el-table-column prop="priority" label="Priority" width="80" />
            <el-table-column label="Enabled" width="100">
              <template #default="{ row }">
                <el-switch v-model="row.enabled" @change="toggleGroupEnabled(row)" />
              </template>
            </el-table-column>
            <el-table-column label="Actions" width="120">
              <template #default="{ row }">
                <el-button size="small" link type="primary" @click="openGroupDialog(row)">Edit</el-button>
              </template>
            </el-table-column>
          </el-table>
          <el-empty v-if="!pgLoading && pgGroups.length === 0" description="No parallel groups configured yet" />
        </el-card>

        <el-dialog v-model="groupDialogVisible" :title="`Edit Group — ${editingGroup.name ?? ''}`" width="620px">
          <el-form :model="editingGroup" label-width="120px">
            <el-form-item label="Name">
              <el-input v-model="editingGroup.name" />
            </el-form-item>
            <el-form-item label="Description">
              <el-input v-model="editingGroup.description" type="textarea" :rows="2" />
            </el-form-item>
            <el-form-item label="Strategy">
              <el-select v-model="editingGroup.strategy" style="width:100%">
                <el-option label="parallel" value="parallel" />
                <el-option label="sequential" value="sequential" />
                <el-option label="fan-out" value="fan_out" />
              </el-select>
            </el-form-item>
            <el-form-item label="Agent Slugs">
              <el-select v-model="editingGroup.agent_slugs" multiple filterable allow-create default-first-option style="width:100%">
                <el-option v-for="a in agents" :key="a.agent_slug" :label="a.agent_slug" :value="a.agent_slug" />
              </el-select>
              <div class="form-tip">Select which agents run in this parallel group</div>
            </el-form-item>
            <el-form-item label="Priority">
              <el-input-number v-model="editingGroup.priority" :min="0" :max="999" />
            </el-form-item>
            <el-form-item label="Enabled">
              <el-switch v-model="editingGroup.enabled" />
            </el-form-item>
          </el-form>
          <template #footer>
            <el-button @click="groupDialogVisible = false">Cancel</el-button>
            <el-button type="primary" @click="saveParallelGroup">Save & Hot Reload</el-button>
          </template>
        </el-dialog>
      </el-tab-pane>

      <el-tab-pane label="Swarm V20 — Agent Prompts" name="prompts">
        <el-card>
          <template #header>
            <div class="toolbar">
              <span>Per-Agent Prompt Templates</span>
              <el-button size="small" @click="loadPrompts" :loading="promptsLoading">{{ $t('common.refresh') }}</el-button>
            </div>
          </template>
          <el-table :data="prompts" v-loading="promptsLoading" style="width: 100%">
            <el-table-column prop="agent_slug" label="Agent Slug" width="180" />
            <el-table-column label="Preview" min-width="300">
              <template #default="{ row }">
                <div class="prompt-preview">{{ (row.prompt_template ?? '').slice(0, 120) }}{{ (row.prompt_template ?? '').length > 120 ? '…' : '' }}</div>
              </template>
            </el-table-column>
            <el-table-column prop="is_active" label="Active" width="80">
              <template #default="{ row }">
                <el-tag :type="row.is_active ? 'success' : 'info'" size="small">{{ row.is_active ? '✓' : '—' }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="priority" label="Priority" width="80" />
            <el-table-column label="Actions" width="120">
              <template #default="{ row }">
                <el-button size="small" link type="primary" @click="openPromptDialog(row)">Edit</el-button>
              </template>
            </el-table-column>
          </el-table>
          <el-empty v-if="!promptsLoading && prompts.length === 0" description="No agent prompts configured yet" />
        </el-card>

        <el-dialog v-model="promptDialogVisible" :title="`Edit Prompt — ${editingPrompt.agent_slug ?? ''}`" width="680px">
          <el-form :model="editingPrompt" label-width="100px">
            <el-form-item label="Agent Slug">
              <el-input :model-value="editingPrompt.agent_slug" disabled />
            </el-form-item>
            <el-form-item label="Template">
              <el-input v-model="editingPrompt.prompt_template" type="textarea" :rows="8" />
            </el-form-item>
            <el-form-item label="Active">
              <el-switch v-model="editingPrompt.is_active" />
            </el-form-item>
            <el-form-item label="Priority">
              <el-input-number v-model="editingPrompt.priority" :min="0" :max="999" />
            </el-form-item>
          </el-form>
          <template #footer>
            <el-button @click="promptDialogVisible = false">Cancel</el-button>
            <el-button type="primary" @click="savePrompt">Save & Hot Reload</el-button>
          </template>
        </el-dialog>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<style lang="scss" scoped>
.agents-page {
  padding: 24px;
  height: 100%;
  width: 100%;
  overflow: auto;
  box-sizing: border-box;
}
.toolbar { display: flex; justify-content: space-between; align-items: center; }
.muted { color: #c0c4cc; font-size: 12px; }
.form-tip { color: #909399; font-size: 12px; margin-top: 4px; }
.prompt-preview {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  background: #f5f7fa;
  padding: 6px 10px;
  border-radius: 4px;
  color: #606266;
  white-space: pre-wrap;
}
</style>