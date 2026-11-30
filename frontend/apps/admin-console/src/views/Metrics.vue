<script setup lang="ts">
import { ref, onMounted, onUnmounted, computed } from 'vue'
import { useAppI18n } from '@agentportcore/engine-ui-kit'
import { ElMessage } from 'element-plus'
import { CopyDocument } from '@element-plus/icons-vue'

const { t } = useAppI18n()

// ── Tab switch ───────────────────────────────────────────────
const activeTab = ref<'metrics' | 'otel'>('metrics')

// ── Tab 1: Prometheus Metrics ────────────────────────────────
const metricsText = ref('')
const metricsLoading = ref(false)
const metricsEndpoint = '/api/engine/v1/metrics/prometheus'
const metricFilter = ref('')
const copied = ref(false)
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

async function copyMetrics() {
  try {
    await navigator.clipboard.writeText(metricsText.value)
    copied.value = true
    ElMessage.success('已复制到剪贴板')
    setTimeout(() => (copied.value = false), 1500)
  } catch {
    ElMessage.error('复制失败')
  }
}

interface TokenSeg { cls: string; text: string }
interface MetricLine { idx: number; segs: TokenSeg[] }

const highlightedLines = computed<MetricLine[]>(() => {
  const text = metricsText.value || ''
  return text.split('\n').map((line, idx) => {
    const segs: TokenSeg[] = []
    if (line.trim() === '') {
      segs.push({ cls: 'tok-blank', text: ' ' })
    } else if (line.startsWith('#')) {
      segs.push({ cls: 'tok-comment', text: line })
    } else {
      const m = line.match(/^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{[^}]*\})?(\s+)(-?[0-9.eE+\-]+|NaN|\+Inf|-Inf)(\s+.*)?$/)
      if (m) {
        segs.push({ cls: 'tok-name', text: m[1] })
        if (m[2]) segs.push({ cls: 'tok-labels', text: m[2] })
        segs.push({ cls: 'tok-ws', text: m[3] })
        segs.push({ cls: 'tok-value', text: m[4] })
        if (m[5]) segs.push({ cls: 'tok-ts', text: m[5] })
      } else {
        segs.push({ cls: 'tok-plain', text: line })
      }
    }
    return { idx: idx + 1, segs }
  })
})

const filteredLines = computed<MetricLine[]>(() => {
  const f = metricFilter.value.trim().toLowerCase()
  if (!f) return highlightedLines.value
  return highlightedLines.value.filter(l =>
    l.segs.some(s => s.text.toLowerCase().includes(f))
  )
})

const metricSeriesCount = computed(() =>
  highlightedLines.value.filter(l => l.segs.some(s => s.cls === 'tok-name')).length
)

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

// ── Traces list (time desc, paginated) ────────────────────────
interface TraceSummary {
  trace_id: string
  root_span_name: string
  span_count: number
  start_time: number | null
  end_time: number | null
  duration_ms: number | null
  has_error: boolean
}
const traces = ref<TraceSummary[]>([])
const tracesTotal = ref(0)
const tracesLoading = ref(false)
const tracesPage = ref(1)
const tracesPageSize = ref(20)
const selectedTraceId = ref('')
let tracesTimer: ReturnType<typeof setInterval> | null = null

async function loadTraces() {
  tracesLoading.value = true
  try {
    const offset = (tracesPage.value - 1) * tracesPageSize.value
    const resp = await fetch(`/api/engine/v1/otel/traces?limit=${tracesPageSize.value}&offset=${offset}`)
    const data = await resp.json()
    traces.value = data.traces || []
    tracesTotal.value = data.total || 0
  } catch {
    traces.value = []
    tracesTotal.value = 0
  } finally {
    tracesLoading.value = false
  }
}

function selectTrace(tid: string) {
  selectedTraceId.value = tid
  otelTraceId.value = tid
  loadOtelTrace()
}

function formatTime(ts: number | null): string {
  if (!ts) return '—'
  const d = new Date(ts * 1000)
  return d.toLocaleString('zh-CN', { hour12: false })
}

function formatDuration(ms: number | null): string {
  if (ms == null) return '—'
  if (ms < 1000) return `${ms.toFixed(1)} ms`
  return `${(ms / 1000).toFixed(2)} s`
}

async function loadOtelMeta() {
  try {
    const resp = await fetch('/api/engine/v1/otel/step-spans')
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
    const resp = await fetch(`/api/engine/v1/otel/traces/${encodeURIComponent(tid)}`)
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
  loadTraces()
  tracesTimer = setInterval(loadTraces, 15000)
})
onUnmounted(() => {
  if (metricsTimer) clearInterval(metricsTimer)
  if (tracesTimer) clearInterval(tracesTimer)
})
</script>

<template>
  <div class="metrics-page">
    <el-tabs v-model="activeTab" class="main-tabs">
      <!-- ════════════════════ Tab 1: Prometheus ════════════════════ -->
      <el-tab-pane label="Prometheus Metrics" name="metrics">
        <el-card>
          <template #header>
            <div class="toolbar">
              <div class="toolbar-left">
                <span>{{ $t('admin.metrics') }}</span>
                <el-tag size="small" type="info" effect="plain">指标序列 {{ metricSeriesCount }}</el-tag>
                <el-tag size="small" type="info" effect="plain">源 {{ metricsEndpoint }}</el-tag>
              </div>
              <div class="toolbar-right">
                <el-input
                  v-model="metricFilter"
                  placeholder="筛选指标名 / 标签"
                  clearable
                  size="small"
                  style="width: 220px"
                />
                <el-button size="small" :icon="CopyDocument" @click="copyMetrics">{{ copied ? '已复制' : '复制' }}</el-button>
                <el-button size="small" @click="loadMetrics" :loading="metricsLoading">{{ $t('common.refresh') }}</el-button>
              </div>
            </div>
          </template>
          <div class="metrics-output">
            <div v-for="line in filteredLines" :key="line.idx" class="metric-line">
              <span class="line-no">{{ line.idx }}</span>
              <code class="line-code">
                <span v-for="(seg, i) in line.segs" :key="i" :class="seg.cls">{{ seg.text }}</span>
              </code>
            </div>
          </div>
        </el-card>
      </el-tab-pane>

      <!-- ════════════════════ Tab 2: OTel Trace ════════════════════ -->
      <el-tab-pane label="OTel Trace" name="otel">
        <el-card class="otel-card">
          <template #header>
            <div class="otel-header">
              <span>🔍 OpenTelemetry Trace Explorer</span>
              <div class="otel-header-right">
                <span class="otel-meta" v-if="otelMeta">
                  enabled=<b>{{ otelMeta.enabled }}</b>
                  active_spans=<b>{{ otelMeta.active_spans }}</b>
                  mode=<b>{{ otelMeta.mode }}</b>
                </span>
                <el-button size="small" @click="loadTraces" :loading="tracesLoading">{{ $t('common.refresh') }}</el-button>
              </div>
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

          <h4 class="section-title">Traces 列表（按时间降序）</h4>
          <el-table
            :data="traces"
            v-loading="tracesLoading"
            stripe
            size="small"
            height="300"
            @row-click="(row: TraceSummary) => selectTrace(row.trace_id)"
            class="trace-table"
            row-class-name="trace-row"
          >
            <el-table-column label="Trace ID" width="220">
              <template #default="{ row }">
                <code class="trace-id">{{ row.trace_id }}</code>
              </template>
            </el-table-column>
            <el-table-column prop="root_span_name" label="Root Span" min-width="200" show-overflow-tooltip />
            <el-table-column prop="span_count" label="Spans" width="80" align="center" />
            <el-table-column label="开始时间" width="180">
              <template #default="{ row }">{{ formatTime(row.start_time) }}</template>
            </el-table-column>
            <el-table-column label="耗时" width="110">
              <template #default="{ row }">{{ formatDuration(row.duration_ms) }}</template>
            </el-table-column>
            <el-table-column label="状态" width="90" align="center">
              <template #default="{ row }">
                <el-tag v-if="row.has_error" type="danger" size="small">ERROR</el-tag>
                <el-tag v-else type="success" size="small">OK</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="110" align="center">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click.stop="selectTrace(row.trace_id)">查看瀑布图</el-button>
              </template>
            </el-table-column>
          </el-table>
          <div class="trace-pager">
            <el-pagination
              background
              layout="total, sizes, prev, pager, next, jumper"
              :total="tracesTotal"
              v-model:current-page="tracesPage"
              v-model:page-size="tracesPageSize"
              :page-sizes="[10, 20, 50, 100]"
              @size-change="loadTraces"
              @current-change="loadTraces"
            />
          </div>

          <div v-if="otelError" class="otel-error">⚠️ {{ otelError }}</div>

          <!-- Waterfall -->
          <div v-if="otelSpans.length > 0" class="waterfall-wrap">
            <div class="waterfall-title">
              Span 瀑布图 — <code>{{ selectedTraceId || otelTraceId }}</code>（{{ (waterfallData.totalDuration * 1000).toFixed(0) }}ms，{{ otelSpans.length }} spans）
            </div>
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

          <el-empty
            v-else-if="!otelLoading && !otelError && !selectedTraceId"
            description="点击上方 Traces 列表中的记录，或输入 trace_id 查询 Span 瀑布图"
          />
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
.toolbar-left { display: flex; align-items: center; gap: 10px; font-weight: 600; }
.toolbar-right { display: flex; align-items: center; gap: 8px; }

.metrics-output {
  background: #1e1e1e; color: #d4d4d4; border-radius: 8px;
  max-height: 620px; overflow: auto; font-size: 12px; line-height: 1.6;
  font-family: 'SF Mono', Menlo, Consolas, monospace;
  counter-reset: line;
}
.metric-line {
  display: flex; white-space: pre;
}
.line-no {
  display: inline-block; width: 44px; flex-shrink: 0; text-align: right;
  padding-right: 10px; color: #5a5a5a; user-select: none;
  border-right: 1px solid #333; margin-right: 10px;
}
.line-code { white-space: pre; }
.tok-comment { color: #6a9955; }
.tok-name { color: #9cdcfe; }
.tok-labels { color: #ce9178; }
.tok-value { color: #b5cea8; font-weight: 600; }
.tok-ts { color: #808080; }
.tok-ws { }
.tok-plain { color: #d4d4d4; }
.tok-blank { color: #1e1e1e; }

.otel-card { margin-top: 16px; }
.otel-header {
  display: flex; justify-content: space-between; align-items: center; font-weight: 600;
}
.otel-header-right { display: flex; align-items: center; gap: 12px; }
.otel-meta { font-size: 12px; color: #94a3b8; }
.otel-toolbar { display: flex; gap: 12px; margin-bottom: 12px; }
.otel-error {
  background: #7f1d1d; color: #fca5a5; padding: 8px 12px; border-radius: 6px;
  font-size: 13px; margin-bottom: 12px;
}
.section-title {
  font-size: 13px; color: #606266; margin: 16px 0 8px;
  padding-left: 8px; border-left: 3px solid #409eff;
}
.trace-table { cursor: pointer; }
.trace-id { font-family: 'SF Mono', Menlo, Consolas, monospace; font-size: 11px; color: #409eff; }
.trace-pager { display: flex; justify-content: flex-end; margin: 10px 0 4px; }

.waterfall-wrap {
  border: 1px solid #334155; border-radius: 8px; overflow: hidden; background: #0f172a;
  margin-top: 12px;
}
.waterfall-title {
  background: #1e293b; color: #e2e8f0; font-size: 13px; padding: 8px 12px;
  border-bottom: 1px solid #334155;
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