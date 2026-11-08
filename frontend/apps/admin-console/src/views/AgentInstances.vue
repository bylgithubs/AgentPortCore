<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { engineApi } from '@agentportcore/shared-lib'
import { useAppI18n } from '@agentportcore/engine-ui-kit'
import type { AgentConfigInstance, AgentInfo } from '@agentportcore/shared-lib'

const { t } = useAppI18n()

const planLevelLabels: Record<string, { label: string; type: string }> = {
  direct: { label: t('agent.planDirect'), type: 'info' },
  sequential: { label: t('agent.planSequential'), type: '' },
  plan_execute: { label: t('agent.planExecute'), type: 'success' },
  full_orchestration: { label: t('agent.planFull'), type: 'warning' },
  group_chat: { label: t('agent.planGroupChat'), type: 'danger' },
  handoff: { label: 'handoff', type: 'primary' },
}

const planOrder = ['direct', 'sequential', 'plan_execute', 'full_orchestration', 'group_chat', 'handoff']

function sortedPlanLevels(levels?: string[]): string[] {
  if (!levels?.length) return ['direct']
  return [...levels].sort((a, b) => planOrder.indexOf(a) - planOrder.indexOf(b))
}

function planTagStyle(level: string) {
  const m = planLevelLabels[level] ?? { label: level, type: 'info' }
  return { type: m.type, effect: 'plain' as const }
}

const instances = ref<AgentConfigInstance[]>([])
const skeletons = ref<AgentInfo[]>([])
const loading = ref(false)
const tenantId = ref('default-tenant')
const userId = ref('default-user')
const departmentId = ref('default-dept')
const showCreateDialog = ref(false)
const createForm = ref({
  manifest_slug: 'ChatbotAgent',
  tenant_id: 'default-tenant',
  owner_user_id: 'default-user',
  share_scope: 'private' as 'private' | 'department' | 'tenant' | 'public',
  config_overrides: '{}',
})

const showEditDialog = ref(false)
const editingId = ref<string | null>(null)
const editForm = ref({
  manifest_slug: '',
  share_scope: 'private' as 'private' | 'department' | 'tenant' | 'public',
  config_overrides: '{}',
})
const editLoading = ref(false)

async function loadInstances() {
  loading.value = true
  try {
    instances.value = await engineApi.listVisibleInstances(
      tenantId.value,
      userId.value,
      departmentId.value,
    )
  } catch {
    instances.value = [
      { instance_id: 'inst_001', manifest_slug: 'ResearchAgent', manifest_name: '研究 Agent', version: '1.2.0', description: '研究任务专用实例', is_default: true, is_owner: true, share_scope: 'tenant', is_subagent: false, supported_plan_levels: ['sequential', 'plan_execute'], can_orchestrate: true, exposes_as_tool: false },
      { instance_id: 'inst_002', manifest_slug: 'CodeGenAgent', manifest_name: '代码生成 Agent', version: '2.0.1', description: '代码生成实例，可作为工具被调用', is_default: false, is_owner: true, share_scope: 'department', is_subagent: false, supported_plan_levels: ['direct', 'sequential'], can_orchestrate: false, exposes_as_tool: true },
      { instance_id: 'inst_003', manifest_slug: 'ChatbotAgent', manifest_name: '对话 Agent', version: '1.0.0', description: '通用对话实例', is_default: false, is_owner: true, share_scope: 'private', is_subagent: false, supported_plan_levels: ['direct'], can_orchestrate: false, exposes_as_tool: false },
    ]
  } finally {
    loading.value = false
  }
}

async function handleCreate() {
  try {
    const overrides = JSON.parse(createForm.value.config_overrides || '{}')
    await engineApi.createInstance({
      manifest_slug: createForm.value.manifest_slug,
      tenant_id: createForm.value.tenant_id,
      owner_user_id: createForm.value.owner_user_id,
      share_scope: createForm.value.share_scope,
      config_overrides: overrides,
    })
    showCreateDialog.value = false
    await loadInstances()
  } catch (err) {
    console.error('Create instance failed:', err)
  }
}

async function loadSkeletons() {
  try {
    skeletons.value = await engineApi.listAgents()
  } catch (err) {
    console.error('Load skeletons failed:', err)
    skeletons.value = []
  }
}

async function handleEdit(row: AgentConfigInstance) {
  editingId.value = row.instance_id
  editForm.value.manifest_slug = row.manifest_slug
  editForm.value.share_scope = row.share_scope
  editForm.value.config_overrides = '{}'
  showEditDialog.value = true
  try {
    const detail = await engineApi.getInstance(row.instance_id)
    editForm.value.config_overrides = JSON.stringify(detail.config_overrides || {}, null, 2)
    editForm.value.share_scope = detail.share_scope as 'private' | 'department' | 'tenant' | 'public'
  } catch (err) {
    console.error('Load instance detail failed:', err)
  }
}

async function handleUpdate() {
  if (!editingId.value) return
  try {
    const overrides = JSON.parse(editForm.value.config_overrides || '{}')
    editLoading.value = true
    await engineApi.updateInstance(editingId.value, {
      config_overrides: overrides,
      share_scope: editForm.value.share_scope,
    })
    showEditDialog.value = false
    await loadInstances()
  } catch (err) {
    console.error('Update instance failed:', err)
  } finally {
    editLoading.value = false
  }
}

async function handleDelete(row: AgentConfigInstance) {
  try {
    await engineApi.deleteInstance(row.instance_id)
    await loadInstances()
  } catch (err) {
    console.error('Delete instance failed:', err)
  }
}

async function handleSetDefault(row: AgentConfigInstance) {
  try {
    await engineApi.setDefaultInstance(tenantId.value, row.instance_id)
    await loadInstances()
  } catch (err) {
    console.error('Set default failed:', err)
  }
}

onMounted(() => {
  loadInstances()
  loadSkeletons()
})
</script>

<template>
  <div class="instances-page">
    <el-card>
      <template #header>
        <div class="toolbar">
          <span>{{ $t('agent.instanceMgmt') }}</span>
          <div>
            <el-input v-model="tenantId" size="small" style="width: 140px; margin-right: 8px" placeholder="tenant_id" />
            <el-input v-model="userId" size="small" style="width: 140px; margin-right: 8px" placeholder="user_id" />
            <el-input v-model="departmentId" size="small" style="width: 140px; margin-right: 8px" placeholder="dept_id" />
            <el-button size="small" type="primary" @click="showCreateDialog = true">+ {{ $t('knowledge.createInstance') }}</el-button>
            <el-button size="small" @click="loadInstances" :loading="loading">{{ $t('common.refresh') }}</el-button>
          </div>
        </div>
      </template>

      <el-table :data="instances" v-loading="loading" style="width: 100%">
        <el-table-column prop="instance_id" :label="$t('agent.instance') + ' ID'" width="220" show-overflow-tooltip />
        <el-table-column prop="manifest_slug" :label="$t('agent.skeleton') + ' Slug'" width="160" />
        <el-table-column :label="$t('agent.planMode')" width="280">
          <template #default="{ row }">
            <div style="display: flex; flex-wrap: wrap; gap: 4px">
              <el-tag
                v-for="level in sortedPlanLevels(row.supported_plan_levels)"
                :key="level"
                size="small"
                :type="planTagStyle(level).type as any"
                effect="plain"
              >
                {{ planLevelLabels[level]?.label ?? level }}
              </el-tag>
              <el-tag v-if="row.can_orchestrate" size="small" type="success" effect="dark" :title="$t('agent.canOrchestrate')">
                Orchestrator
              </el-tag>
              <el-tag v-if="row.exposes_as_tool" size="small" type="warning" effect="plain" title="Can be called as Tool">
                AsTool
              </el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="description" :label="$t('common.description')" show-overflow-tooltip />
        <el-table-column :label="$t('common.scope')" width="140">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_default ? 'primary' : row.is_owner ? 'success' : 'info'">
              {{ row.is_default ? $t('agent.defaultScope') : row.is_owner ? $t('agent.myScopeLabel') : row.share_scope }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="version" :label="$t('common.version')" width="80" />
        <el-table-column :label="$t('common.operation')" width="260" fixed="right">
          <template #default="{ row }">
            <el-button size="small" type="primary" link @click="handleEdit(row)">
              {{ $t('common.edit') }}
            </el-button>
            <el-button size="small" type="primary" link @click="handleSetDefault(row)" :disabled="row.is_default">
              {{ $t('agent.setDefault') }}
            </el-button>
            <el-button size="small" type="danger" link @click="handleDelete(row)" :disabled="row.is_default">
              {{ $t('common.delete') }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!loading && instances.length === 0" :description="$t('agent.noInstances')" />
    </el-card>

    <el-dialog v-model="showCreateDialog"  :title="$t('knowledge.createInstanceTitle')" width="520px">
      <el-form :model="createForm" label-width="110px">
        <el-form-item :label="$t('agent.skeleton') + ' Slug'">
          <el-select v-model="createForm.manifest_slug" placeholder="Select skeleton" filterable style="width: 100%">
            <el-option
              v-for="sk in skeletons"
              :key="sk.id"
              :label="`${sk.name} (${sk.id})`"
              :value="sk.id"
            >
              <span style="display: flex; justify-content: space-between; align-items: center; gap: 8px;">
                <span>{{ sk.name }} <span class="muted">({{ sk.id }})</span></span>
                <span style="display: flex; gap: 4px;">
                  <el-tag v-if="sk.can_orchestrate" size="small" type="success" effect="dark">Orchestrator</el-tag>
                  <el-tag v-if="sk.exposes_as_tool" size="small" type="warning" effect="plain">AsTool</el-tag>
                </span>
              </span>
            </el-option>
          </el-select>
        </el-form-item>
        <el-form-item :label="$t('common.tenant') + ' ID'">
          <el-input v-model="createForm.tenant_id" />
        </el-form-item>
        <el-form-item label="Owner User ID">
          <el-input v-model="createForm.owner_user_id" />
        </el-form-item>
        <el-form-item :label="$t('agent.sharedScope')">
          <el-select v-model="createForm.share_scope">
            <el-option :label="$t('agent.privateOnly')" value="private" />
            <el-option :label="$t('agent.deptShared')" value="department" />
            <el-option :label="$t('agent.tenantShared')" value="tenant" />
            <el-option :label="$t('agent.publicLabel')" value="public" />
          </el-select>
        </el-form-item>
        <el-form-item label="config_overrides (JSON)">
          <el-input v-model="createForm.config_overrides" type="textarea" :rows="4" placeholder='{"temperature": 0.7}' />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showCreateDialog = false">{{ $t('common.cancel') }}</el-button>
        <el-button type="primary" @click="handleCreate">{{ $t('common.create') }}</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showEditDialog" :title="$t('agent.editInstance')" width="520px">
      <el-form :model="editForm" label-width="110px">
        <el-form-item :label="$t('agent.skeleton') + ' Slug'">
          <el-input v-model="editForm.manifest_slug" disabled />
        </el-form-item>
        <el-form-item :label="$t('agent.sharedScope')">
          <el-select v-model="editForm.share_scope">
            <el-option :label="$t('agent.privateOnly')" value="private" />
            <el-option :label="$t('agent.deptShared')" value="department" />
            <el-option :label="$t('agent.tenantShared')" value="tenant" />
            <el-option :label="$t('agent.publicLabel')" value="public" />
          </el-select>
        </el-form-item>
        <el-form-item label="config_overrides (JSON)">
          <el-input v-model="editForm.config_overrides" type="textarea" :rows="8" placeholder='{"temperature": 0.7}' />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showEditDialog = false">{{ $t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="editLoading" @click="handleUpdate">{{ $t('common.save') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style lang="scss" scoped>
.instances-page {
  padding: 24px;
  height: 100%;
  width: 100%;
  overflow: auto;
  box-sizing: border-box;
}
.toolbar { display: flex; justify-content: space-between; align-items: center; }
.muted { color: #c0c4cc; font-size: 12px; }
</style>