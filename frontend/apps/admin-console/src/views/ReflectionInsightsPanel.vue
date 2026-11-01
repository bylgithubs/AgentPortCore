<template>
  <div class="reflection-insights-panel">
    <el-card>
      <template #header>
        <div class="header">
          <span>Phase 31 Reflection Insights ({{ runId }})</span>
          <div class="header-actions">
            <el-button :icon="Refresh" circle @click="load" :loading="loading" />
          </div>
        </div>
      </template>
      <el-empty v-if="!runId" description="Input Run ID above" />
      <div v-else-if="loading" class="loading">Loading...</div>
      <el-empty v-else-if="!insights.length" description="No reflection insights" />
      <div v-else>
        <el-steps direction="vertical" :active="insights.length - 1" :process-status="'success'">
          <el-step
            v-for="(ins, i) in insights"
            :key="i"
            :title="ins.type || 'insight'"
            :description="ins.text || ins.summary || JSON.stringify(ins).slice(0, 200)"
            :status="stepStatus(ins)"
          >
            <template #status>
              <el-tag :type="confidenceTagType(ins.confidence)" size="small">
                conf: {{ (ins.confidence ?? 0).toFixed(2) }}
              </el-tag>
            </template>
          </el-step>
        </el-steps>
        <el-divider />
        <el-table v-if="patches.length" :data="patches" stripe size="small">
          <el-table-column label="Plan Patch Suggestions" :default-sort="{ prop: 'confidence', order: 'descending' }">
            <template #default="{ row }">
              <div>{{ row.patch_reason || row.reason || JSON.stringify(row).slice(0, 200) }}</div>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { engineClient } from '@agentportcore/shared-lib'

const props = defineProps<{ runId?: string }>()
const runId = ref(props.runId || '')
const loading = ref(false)
const data = ref<any>({ insights: [], plan_patches: [] })
const insights = computed(() => data.value.insights || [])
const patches = computed(() => data.value.plan_patches || [])

function stepStatus(ins: any): string {
  const c = ins.confidence ?? 0
  if (c >= 0.7) return 'success'
  if (c >= 0.4) return 'process'
  return 'wait'
}

function confidenceTagType(c: number): string {
  if (c >= 0.7) return 'success'
  if (c >= 0.4) return 'warning'
  return 'info'
}

async function load() {
  if (!runId.value.trim()) return
  loading.value = true
  try {
    data.value = (await engineClient.get(`/v3/reflection/insights/${runId.value}`)).data
  } catch {}
  loading.value = false
}

onMounted(() => { if (runId.value) load() })
</script>

<style lang="scss" scoped>
.reflection-insights-panel { padding: 16px; }
.header { display: flex; justify-content: space-between; align-items: center; }
.header-actions { display: flex; gap: 8px; }
.loading { text-align: center; padding: 60px; color: #909399; }
</style>