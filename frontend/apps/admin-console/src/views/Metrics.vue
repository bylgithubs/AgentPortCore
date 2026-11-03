<script setup lang="ts">
import { ref, onMounted, onUnmounted, computed, h } from 'vue'
import { useAppI18n } from '@agentportcore/engine-ui-kit'

const { t } = useAppI18n()

// ── Tab switch ───────────────────────────────────────────────
const activeTab = ref<'metrics' | 'otel'>('metrics')

// ── Tab 1: Prometheus Metrics ────────────────────────────────
const metricsText = ref('')
const metricsLoading = ref(false)
const metricsEndpoint = '/api/engine/v1/metrics'
let metricsTimer: ReturnType<typeof setInterval> | null = null

async function loadMetrics() {
  metricsLoading.value = true
  try {
    const resp = await fetch(metricsEndpoint)
    metricsText.value = await resp.text()
  } catch (e: any) {
    metricsText.value = t('metrics.cannotConnect', { endpoint: metricsEndpoint, message: e?.message || t('metrics.serviceNotStarted') })
      + '\n\n' + t('metrics.hint')
  } finally {
    metricsLoading.value = false
  }
}

// ── Tab 2: OTel Trace ────────────────────────────────────────
const otelTraceId = ref('')
const otelLoading = ref(false)
const otelError = ref('')
const otelSpans = ref<OtelSpan[]>([])
const otelMeta = ref<{ enabled: boolean; active_spans: number; mode: string } | null>(null)
const spanDetail = ref<OtelSpan | null>(null)

interface OtelSpan {
  name: string
  trace_id: string
  span_id: string
  parent_span_id: string | null
  start_time: number
  end_time: number | null
  duration_ms: number | null
  attributes: Record<string, any>
  events: any[]
  status: string
}

async function loadOtelMeta() {
  try {
    const resp = await fetch('/api/engine/v1/observability/otel/step-spans')
    otelMeta.value = await resp.json()
  } catch { /* silently ignore */ }
}

async function loadOtelTrace() {
  const tid = otelTraceId.value.trim()
  if (!tid) { otelError.value = '请输入 trace_id 或 run_id'; return }
  otelLoading.value = true
  otelError.value = ''
  otelSpans.value = []
  try {
    const resp = await fetch(`/api/engine/v1/observability/otel/traces/${encodeURIComponent(tid)}`)
    if (!resp.ok) { otelError.value = `HTTP ${resp.status}: ${resp.statusText}`; return }
    const data = await resp.json()
    otelSpans.value = (data.spans || []) as OtelSpan[]
    if (otelSpans.value.length === 0) {
      otelError.value = `trace_id="${tid}" 下没有 spans。请确认 run 已执行且 otel_step_span_export=true`
    }
  } catch (e: any) {
    otelError.value = e?.message || '请求失败'
  } finally {
    otelLoading.value = false
  }
}

// ── Waterfall layout ──────────────────────────────────────────
const WATERFALL_WIDTH = 800
const WATERFALL_ROW_H = 22
const WATERFALL_HEADER_H = 28

const waterfallData = computed(() => {
  if (otelSpans.value.length === 0) return { rows: [] as any[], totalDuration: 0, minStart: 0 }

  const spans = otelSpans.value
  const minStart = Math.min(...spans.map(s => s.start_time))
  const maxEnd = Math.max(...spans.map(s => s.end_time ?? s.start_time))
  const totalDuration = Math.max(maxEnd - minStart, 0.001)

  const sorted = [...spans].sort((a, b) => a.start_time - b.start_time)

  const rows = sorted.map((s, idx) => {
    const startOffset = (s.start_time - minStart) / totalDuration
    const endOffset = ((s.end_time ?? s.start_time) - minStart) / totalDuration
    const width = Math.max(endOffset - startOffset, 0.001)
    const dur = s.duration_ms ?? ((s.end_time ? (s.end_time - s.start_time) * 1000 : 0))
    const y = WATERFALL_HEADER_H + idx * WATERFALL_ROW_H
    const x = startOffset * WATERFALL_WIDTH
    const w = width * WATERFALL_WIDTH
    const color = s.status === 'ERROR' ? '#ef4444' : s.attributes?.['agentportcore.success'] === false ? '#f59e0b' : '#3b82f6'
    const isRunSpan = s.name.startsWith('run.')
    const isAgentSpan = /swarm_v20\.route/.test(s.name) || s.name.includes('.agent')
    return { span: s, x, y, w, dur, color, isRunSpan, isAgentSpan, idx }
  })

  return { rows, totalDuration, minStart }
})

function closeSpanDetail() { spanDetail.value = null }

onMounted(() => {
  loadMetrics()
  metricsTimer = setInterval(loadMetrics, 15000)
  loadOtelMeta()
})
onUnmounted(() => { if (metricsTimer) clearInterval(metricsTimer) })
</script>

<template>
  <div class="metrics-page">
    <el-tabs v-model="activeTab" class="main-tabs">
      <!-- ════════════════════ Tab 1: Prometheus ════════════════════ -->
      <el-tab-pane label="Prometheus Metrics" name="metrics">
        <el-card>
          <template #header>
            <div class="toolbar">
              <span>{{ $t('admin.metrics') }}</span>
              <el-button size="small" @click="loadMetrics" :loading="metricsLoading">{{ $t('common.refresh') }}</el-button>
            </div>
          </template>
          <pre class="metrics-output"><code>{{ metricsText }}</code></pre>
        </el-card>
      </el-tab-pane>

      <!-- ════════════════════ Tab 2: OTel Trace ════════════════════ -->
      <el-tab-pane label="OTel Trace" name="otel">
        <el-card class="otel-card">
          <template #header>
            <div class="otel-header">
              <span>🔍 OpenTelemetry Trace Explorer</span>
              <span class="otel-meta" v-if="otelMeta">
                enabled=<b>{{ otelMeta.enabled }}</b>
                active_spans=<b>{{ otelMeta.active_spans }}</b>
                mode=<b>{{ otelMeta.mode }}</b>
              </span>
            </div>
          </template>

          <div class="otel-toolbar">
            <el-input
              v-model="otelTraceId"
              placeholder="输入 trace_id 或 run_id (OTelTracer 用 run_id 作为 trace_id)"
              clearable
              style="flex: 1"
              @keyup.enter="loadOtelTrace"
            />
            <el-button type="primary" @click="loadOtelTrace" :loading="otelLoading">查询</el-button>
          </div>

          <div v-if="otelError" class="otel-error">⚠️ {{ otelError }}</div>

          <!-- Waterfall -->
          <div v-if="otelSpans.length > 0" class="waterfall-wrap">
            <div class="waterfall-header-row">
              <div class="wf-label-col">Span Name</div>
              <div class="wf-timeline-col">Timeline ({{ (waterfallData.totalDuration * 1000).toFixed(0) }}ms)</div>
            </div>

            <svg
              class="waterfall-svg"
              :width="1000"
              :height="waterfallData.rows.length * WATERFALL_ROW_H + WATERFALL_HEADER_H + 4"
            >
              <g v-for="row in waterfallData.rows" :key="row.span.span_id">
                <text
                  :x="2"
                  :y="row.y + 15"
                  class="wf-span-name"
                  :class="{ 'wf-run-span': row.isRunSpan, 'wf-agent-span': row.isAgentSpan }"
                >{{ row.span.name.length > 55 ? row.span.name.slice(0, 52) + '…' : row.span.name }}</text>

                <g :transform="`translate(${380}, 0)`">
                  <line
                    v-for="tick in 11"
                    :key="tick"
                    :x1="(tick - 1) * WATERFALL_WIDTH / 10"
                    :x2="(tick - 1) * WATERFALL_WIDTH / 10"
                    :y1="0"
                    :y2="waterfallData.rows.length * WATERFALL_ROW_H + WATERFALL_HEADER_H"
                    stroke="#334155"
                    stroke-width="0.5"
                    stroke-dasharray="2 2"
                  />
                </g>

                <rect
                  :x="380 + row.x"
                  :y="row.y + 3"
                  :width="Math.max(row.w, 2)"
                  :height="WATERFALL_ROW_H - 6"
                  :fill="row.color"
                  rx="3"
                  class="wf-span-bar"
                  @click="spanDetail = row.span"
                />
                <text
                  v-if="row.w > 30"
                  :x="380 + row.x + 6"
                  :y="row.y + 15"
                  class="wf-spandur"
                >{{ row.dur.toFixed(1) }}ms</text>
              </g>
            </svg>
          </div>

          <el-empty v-else-if="!otelLoading && !otelError" description="输入 trace_id / run_id 查询 OTel Span 瀑布图" />
        </el-card>

        <!-- Span detail drawer -->
        <el-drawer v-model="spanDetail" title="Span Details" size="480px" destroy-on-close>
          <template v-if="spanDetail">
            <el-descriptions :column="1" border>
              <el-descriptions-item label="name">{{ spanDetail.name }}</el-descriptions-item>
              <el-descriptions-item label="trace_id"><code>{{ spanDetail.trace_id }}</code></el-descriptions-item>
              <el-descriptions-item label="span_id"><code>{{ spanDetail.span_id }}</code></el-descriptions-item>
              <el-descriptions-item label="parent_span_id">
                <code v-if="spanDetail.parent_span_id">{{ spanDetail.parent_span_id }}</code>
                <span v-else class="muted">(root span)</span>
              </el-descriptions-item>
              <el-descriptions-item label="duration_ms">{{ (spanDetail.duration_ms ?? ((spanDetail.end_time! - spanDetail.start_time) * 1000)).toFixed(2) }}</el-descriptions-item>
              <el-descriptions-item label="status">
                <el-tag :type="spanDetail.status === 'ERROR' ? 'danger' : 'success'">{{ spanDetail.status }}</el-tag>
              </el-descriptions-item>
            </el-descriptions>

            <h4 style="margin-top:16px">Attributes</h4>
            <el-table :data="Object.entries(spanDetail.attributes || {}).map(([k, v]) => ({ k, v: String(v) }))" size="small" border>
              <el-table-column prop="k" label="Key" width="40%" />
              <el-table-column prop="v" label="Value" />
            </el-table>

            <h4 v-if="spanDetail.events?.length" style="margin-top:16px">Events ({{ spanDetail.events.length }})</h4>
            <div v-for="(ev, i) in spanDetail.events" :key="i" class="otel-event">
              <b>{{ ev.name }}</b>
              <span class="muted">@{{ ((ev.time - spanDetail.start_time) * 1000).toFixed(1) }}ms</span>
              <div v-if="ev.attributes" class="otel-event-attrs">{{ JSON.stringify(ev.attributes) }}</div>
            </div>
          </template>
        </el-drawer>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<style lang="scss" scoped>
.metrics-page {
  padding: 24px;
  height: 100%;
  width: 100%;
  overflow: auto;
  box-sizing: border-box;
}
.main-tabs { width: 100%; }
.toolbar { display: flex; justify-content: space-between; align-items: center; }
.metrics-output {
  background: #1e1e1e; color: #d4d4d4; padding: 16px; border-radius: 8px;
  max-height: 600px; overflow: auto; font-size: 12px; line-height: 1.5;
  margin: 0; white-space: pre-wrap; word-break: break-all;
}
.otel-card { margin-top: 16px; }
.otel-header {
  display: flex; justify-content: space-between; align-items: center; font-weight: 600;
}
.otel-meta { font-size: 12px; color: #94a3b8; }
.otel-toolbar { display: flex; gap: 12px; margin-bottom: 12px; }
.otel-error {
  background: #7f1d1d; color: #fca5a5; padding: 8px 12px; border-radius: 6px;
  font-size: 13px; margin-bottom: 12px;
}

.waterfall-wrap {
  border: 1px solid #334155; border-radius: 8px; overflow: hidden; background: #0f172a;
}
.waterfall-header-row {
  display: flex; background: #1e293b; color: #94a3b8; font-size: 12px;
  padding: 6px 8px; border-bottom: 1px solid #334155;
}
.wf-label-col { width: 380px; flex-shrink: 0; }
.wf-timeline-col { flex: 1; text-align: right; }

.waterfall-svg { display: block; background: #0f172a; }
.wf-span-name { font-family: monospace; font-size: 11px; fill: #cbd5e1; }
.wf-run-span { fill: #fbbf24; font-weight: bold; }
.wf-agent-span { fill: #a78bfa; font-weight: bold; }
.wf-spandur { font-family: monospace; font-size: 10px; fill: white; pointer-events: none; }
.wf-span-bar { cursor: pointer; opacity: 0.85; transition: opacity 0.15s; }
.wf-span-bar:hover { opacity: 1; }

.muted { color: #64748b; font-size: 12px; }
.otel-event {
  border-left: 3px solid #3b82f6; padding: 6px 10px; margin: 4px 0;
  background: #1e293b; border-radius: 4px;
}
.otel-event-attrs { font-size: 11px; color: #94a3b8; margin-top: 4px; }
</style>