<template>
  <div class="reflection-insights-panel">
    <el-card>
      <template #header>
        <div class="header">
          <span>Phase 31 Reflection Insights</span>
          <div class="header-actions">
            <el-select
              v-model="selectedRunId"
              filterable
              clearable
              placeholder="选择最近 Run"
              style="width: 340px"
              :loading="runsLoading"
            >
              <el-option
                v-for="r in runs"
                :key="r.id"
                :label="runLabel(r)"
                :value="r.id"
              />
            </el-select>
            <el-input
              v-model="manualRunId"
              placeholder="或手动输入 run_id"
              style="width: 220px"
              clearable
              @keyup.enter="applyManualRun"
            />
            <el-button :icon="Refresh" circle @click="load" :loading="loading" />
          </div>
        </div>
      </template>

      <el-alert
        v-if="data.note"
        :title="data.note"
        type="info"
        :closable="false"
        show-icon
        style="margin-bottom: 12px"
      />

      <el-empty
        v-if="!selectedRunId"
        :description="runsLoading ? '加载 Run 列表中…' : '暂无 Run，请先执行一次 Agent 运行'"
      />
      <div v-else-if="loading" class="loading">Loading...</div>
      <el-empty
        v-else-if="!insights.length && !patches.length"
        description="该 Run 暂无反思洞察（需启用认知反思 enable_cognitive_reflection）"
      />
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
import { ref, computed, watch, onMounted } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { engineClient, type RunSummary } from '@agentportcore/shared-lib'
import { useRecentRuns } from '../composables/useRecentRuns'

const props = defineProps<{ runId?: string }>()
const { runs, loading: runsLoading, selectedRunId } = useRecentRuns({ initial: props.runId })
const manualRunId = ref('')
const loading = ref(false)
const data = ref<any>({ insights: [], plan_patches: [] })
const insights = computed(() => data.value.insights || [])
const patches = computed(() => data.value.plan_patches || [])

function runLabel(r: RunSummary): string {
  return `${r.agent_slug} · ${r.status} · ${r.id.slice(0, 8)}…`
}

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

function applyManualRun() {
  const v = manualRunId.value.trim()
  if (v) {
    selectedRunId.value = v
    load()
  }
}

watch(selectedRunId, (v) => {
  if (v) load()
})

async function load() {
  const rid = selectedRunId.value.trim()
  if (!rid) return
  loading.value = true
  try {
    data.value = (await engineClient.get(`/v3/reflection/insights/${rid}`)).data
  } catch {
    data.value = { insights: [], plan_patches: [] }
  }
  loading.value = false
}

onMounted(() => {
  if (selectedRunId.value) load()
})
</script>

<style lang="scss" scoped>
.reflection-insights-panel { padding: 16px; height: 100%; overflow: auto; }
.header { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.header-actions { display: flex; gap: 8px; align-items: center; }
.loading { text-align: center; padding: 60px; color: #909399; }
</style>