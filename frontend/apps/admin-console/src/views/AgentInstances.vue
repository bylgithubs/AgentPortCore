<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { engineApi } from '@agentportcore/shared-lib'
import type { AgentConfigInstance } from '@agentportcore/shared-lib'

const planLevelLabels: Record<string, { label: string; type: string }> = {
  direct: { label: '直跑', type: 'info' },
  sequential: { label: '链式', type: '' },
  plan_execute: { label: '规划执行', type: 'success' },
  full_orchestration: { label: '全编排', type: 'warning' },
  group_chat: { label: '群聊', type: 'danger' },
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

async function loadInstances() {
  loading.value = true
  try {
    instances.value = await engineApi.listVisibleInstances(
      tenantId.value,
      userId.value,
      departmentId.value,
    )
  } catch {
    instances.value = []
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

onMounted(loadInstances)
</script>

<template>
  <div class="instances-page">
    <el-card>
      <template #header>
        <div class="toolbar">
          <span>Agent 实例管理</span>
          <div>
            <el-input v-model="tenantId" size="small" style="width: 140px; margin-right: 8px" placeholder="tenant_id" />
            <el-input v-model="userId" size="small" style="width: 140px; margin-right: 8px" placeholder="user_id" />
            <el-input v-model="departmentId" size="small" style="width: 140px; margin-right: 8px" placeholder="dept_id" />
            <el-button size="small" type="primary" @click="showCreateDialog = true">+ 创建实例</el-button>
            <el-button size="small" @click="loadInstances" :loading="loading">刷新</el-button>
          </div>
        </div>
      </template>

      <el-table :data="instances" v-loading="loading" style="width: 100%">
        <el-table-column prop="instance_id" label="实例 ID" width="220" show-overflow-tooltip />
        <el-table-column prop="manifest_slug" label="骨架 Slug" width="160" />
        <el-table-column label="协作模式" width="280">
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
              <el-tag v-if="row.can_orchestrate" size="small" type="success" effect="dark" title="可作为编排骨架">
                Orchestrator
              </el-tag>
              <el-tag v-if="row.exposes_as_tool" size="small" type="warning" effect="plain" title="可作为 Tool 被其他骨架调用">
                AsTool
              </el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="description" label="描述" show-overflow-tooltip />
        <el-table-column label="范围" width="140">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_default ? 'primary' : row.is_owner ? 'success' : 'info'">
              {{ row.is_default ? '默认' : row.is_owner ? '我的' : row.share_scope }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="version" label="版本" width="80" />
        <el-table-column label="操作" width="220" fixed="right">
          <template #default="{ row }">
            <el-button size="small" type="primary" link @click="handleSetDefault(row)" :disabled="row.is_default">
              设为默认
            </el-button>
            <el-button size="small" type="danger" link @click="handleDelete(row)" :disabled="row.is_default">
              删除
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!loading && instances.length === 0" description="暂无 Agent 实例" />
    </el-card>

    <el-dialog v-model="showCreateDialog" title="创建 Agent 实例" width="520px">
      <el-form :model="createForm" label-width="110px">
        <el-form-item label="骨架 Slug">
          <el-input v-model="createForm.manifest_slug" placeholder="ChatbotAgent / ResearchAgent ..." />
        </el-form-item>
        <el-form-item label="租户 ID">
          <el-input v-model="createForm.tenant_id" />
        </el-form-item>
        <el-form-item label="所有者 User ID">
          <el-input v-model="createForm.owner_user_id" />
        </el-form-item>
        <el-form-item label="共享范围">
          <el-select v-model="createForm.share_scope">
            <el-option label="PRIVATE（仅自己）" value="private" />
            <el-option label="DEPARTMENT（部门共享）" value="department" />
            <el-option label="TENANT（租户共享）" value="tenant" />
            <el-option label="PUBLIC（公开）" value="public" />
          </el-select>
        </el-form-item>
        <el-form-item label="config_overrides (JSON)">
          <el-input v-model="createForm.config_overrides" type="textarea" :rows="4" placeholder='{"temperature": 0.7}' />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showCreateDialog = false">取消</el-button>
        <el-button type="primary" @click="handleCreate">创建</el-button>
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