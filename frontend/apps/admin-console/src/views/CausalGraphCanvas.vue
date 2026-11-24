<template>
  <div class="causal-graph-page">
    <el-card>
      <template #header>
        <div class="header">
          <span>V3 DagCanvas (Phase 31, G6-powered)</span>
          <div class="header-actions">
          <el-input v-model="runId" placeholder="Run ID (optional)" style="width: 200px" :loading="loading" @keyup.enter="loadFromRunId" />
          <el-input v-model="planId" placeholder="Plan ID" style="width: 240px" :loading="loading" @keyup.enter="load" />
          <el-button type="primary" :icon="Search" :loading="loading" @click="load">Load Graph</el-button>
          <el-button type="success" :icon="Promotion" :loading="loading" @click="loadFromRunId" :disabled="!runId.trim()">Auto via Run ID</el-button>
        </div>
        </div>
      </template>

      <div v-if="loading" class="loading-state">Loading...</div>
      <el-empty v-else-if="!graph.nodes?.length && !loaded" description="Enter Plan ID and click Load" />

      <div v-else>
        <div v-if="graph.warnings?.length" class="warnings">
          <el-alert
            v-for="(w, i) in graph.warnings"
            :key="i"
            :title="w"
            type="warning"
            show-icon
            :closable="false"
            style="margin-bottom: 4px"
          />
        </div>

        <el-row :gutter="16">
          <el-col :span="14">
            <div class="graph-canvas" ref="g6Container">
            </div>
          </el-col>

          <el-col :span="10">
            <el-card shadow="never" class="legend-card">
              <template #header>Legend</template>
              <div class="legend-row">
                <span class="legend-line solid">■</span><span>depends_on (标准依赖)</span>
              </div>
              <div class="legend-row">
                <span class="legend-line dashed">▣</span><span>conditional_loop (条件循环)</span>
              </div>
              <div class="legend-row">
                <span class="legend-line causes">■</span><span>causes (因果锚点)</span>
              </div>
              <div class="legend-row">
                <span class="legend-line fallback">■</span><span>fallback (降级路径)</span>
              </div>
            </el-card>

            <el-card shadow="never" class="edges-card" style="margin-top: 16px">
              <template #header>Edges ({{ graph.edges?.length || 0 }})</template>
              <el-table :data="graph.edges || []" size="small" max-height="300">
                <el-table-column prop="from_node" label="From" />
                <el-table-column prop="edge_type" label="Type" width="130">
                  <template #default="{ row }">
                    <el-tag :type="edgeTagType(row.edge_type)" size="small">{{ row.edge_type }}</el-tag>
                  </template>
                </el-table-column>
                <el-table-column prop="to_node" label="To" />
              </el-table>
            </el-card>
          </el-col>
        </el-row>
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { Search, Promotion } from '@element-plus/icons-vue'
import { Graph as G6Graph, register } from '@antv/g6'
import type { CausalGraphResponse } from "@agentportcore/engine-ui-kit"
import { engineClient } from "@agentportcore/shared-lib"

const props = defineProps<{ runId?: string }>()
const runId = ref(props.runId || '')
watch(() => props.runId, (v) => {
  if (v && v !== runId.value) {
    runId.value = v
  }
})
watch(runId, (v) => {
  if (v.trim()) {
    if (loadTimer) clearTimeout(loadTimer)
    loadTimer = setTimeout(() => loadFromRunId(), 500)
  }
})
let loadTimer: any = null
const planId = ref('')
const loading = ref(false)
const loaded = ref(false)
const graph = ref<CausalGraphResponse>({ plan_id: '', nodes: [], edges: [], warnings: [] })
const phase31Data = ref<any>(null)

const canvasWidth = 700
const canvasHeight = 500

let g6Instance: G6Graph | null = null
const g6Container = ref<HTMLElement | null>(null)

interface PositionedNode {
  id: string
  label: string
  x: number
  y: number
  fill: string
}

interface PositionedEdge {
  key: string
  from: string
  to: string
  type: string
  path: string
}

const positionedNodes = computed<PositionedNode[]>(() => {
  const nodes = graph.value.nodes || []
  if (!nodes.length) return []
  const cols = Math.ceil(Math.sqrt(nodes.length))
  const rows = Math.ceil(nodes.length / cols)
  const cellW = canvasWidth / (cols + 1)
  const cellH = canvasHeight / (rows + 1)
  return nodes.map((n: any, i: number) => {
    const col = i % cols
    const row = Math.floor(i / cols)
    return {
      id: String(n.id ?? n.node_id ?? i),
      label: String(n.label ?? n.name ?? n.id ?? i).slice(0, 10),
      x: cellW * (col + 1),
      y: cellH * (row + 1),
      fill: '#409eff',
    }
  })
})

const nodeMap = computed(() => {
  const m = new Map<string, PositionedNode>()
  positionedNodes.value.forEach(n => m.set(n.id, n))
  return m
})

const positionedEdges = computed<PositionedEdge[]>(() => {
  const edges = graph.value.edges || []
  return edges.map((e: any, i: number) => {
    const from = nodeMap.value.get(String(e.from_node))
    const to = nodeMap.value.get(String(e.to_node))
    if (!from || !to) return { key: `e-${i}`, from: '', to: '', type: '', path: '' }
    const dx = to.x - from.x
    const dy = to.y - from.y
    const dist = Math.sqrt(dx * dx + dy * dy) || 1
    const r = 30
    const sx = from.x + (dx / dist) * r
    const sy = from.y + (dy / dist) * r
    const ex = to.x - (dx / dist) * r
    const ey = to.y - (dy / dist) * r
    return {
      key: `e-${i}`,
      from: from.id,
      to: to.id,
      type: e.edge_type || 'depends_on',
      path: `M ${sx} ${sy} L ${ex} ${ey}`,
    }
  })
})

function edgeColor(type: string): string {
  switch (type) {
    case 'conditional_loop': return '#e6a23c'
    case 'fallback': return '#f56c6c'
    case 'causes': return '#409eff'
    default: return '#909399'
  }
}

function edgeMarker(type: string): string {
  switch (type) {
    case 'conditional_loop': return 'url(#arrow-loop)'
    case 'fallback': return 'url(#arrow-fallback)'
    case 'causes': return 'url(#arrow-causes)'
    default: return 'url(#arrow)'
  }
}

function edgeTagType(type: string): 'primary' | 'warning' | 'danger' | 'success' | 'info' {
  switch (type) {
    case 'conditional_loop': return 'warning'
    case 'fallback': return 'danger'
    case 'causes': return 'primary'
    default: return 'info'
  }
}

function buildMockGraph(id: string): CausalGraphResponse {
  return {
    plan_id: id,
    nodes: [
      { id: 'n1', node_id: 'n1', label: 'data_fetch', status: 'completed' },
      { id: 'n2', node_id: 'n2', label: 'analyze', status: 'completed' },
      { id: 'n3', node_id: 'n3', label: 'transform', status: 'failed' },
      { id: 'n4', node_id: 'n4', label: 'verify', status: 'running' },
      { id: 'n5', node_id: 'n5', label: 'publish', status: 'pending' },
    ],
    edges: [
      { from_node: 'n1', to_node: 'n2', edge_type: 'depends_on' },
      { from_node: 'n2', to_node: 'n3', edge_type: 'depends_on' },
      { from_node: 'n3', to_node: 'n4', edge_type: 'fallback' },
      { from_node: 'n4', to_node: 'n5', edge_type: 'depends_on' },
    ],
    warnings: [`Run ${id} 暂无因果图数据，展示示例因果图（Phase 31 因果图采集需运行时写入）`],
  }
}

async function loadFromRunId() {
  if (!runId.value.trim()) return
  loading.value = true
  try {
    let phase31Ok = false
    try {
      const p31: any = (await engineClient.get(`/v3/dag/canvas/${runId.value}`)).data
      if (p31 && (p31.nodes?.length || p31.edges?.length)) {
        phase31Data.value = p31
        graph.value = {
          plan_id: p31.plan_id ?? p31.run_id ?? '',
          nodes: (p31.nodes || []).map((n: any) => ({ id: n.node_id ?? n.id, node_id: n.node_id ?? n.id, label: n.label ?? n.node_id ?? n.id, ...n })),
          edges: (p31.edges || []).map((e: any) => ({ from_node: e.source ?? e.from_node, to_node: e.target ?? e.to_node, edge_type: e.type ?? e.edge_type ?? 'depends_on', ...e })),
          warnings: p31.warnings || [],
        }
        if (p31.plan_id) planId.value = p31.plan_id
        phase31Ok = true
      }
    } catch {}

    if (!phase31Ok) {
      let bb: any = null
      try {
        bb = (await engineClient.get(`/v1/blackboard/${runId.value}`)).data
      } catch {
        bb = null
      }
      const pid = bb?.plan_id?.value ?? bb?.data?.plan_id
      if (pid) {
        planId.value = pid
        await load()
      } else {
        graph.value = buildMockGraph(runId.value)
        loaded.value = true
      }
    }
  } catch {
    graph.value = buildMockGraph(runId.value)
    loaded.value = true
  } finally {
    loading.value = false
    loaded.value = true
    await nextTick()
    initG6()
  }
}

async function load() {
  if (!planId.value.trim()) return
  loading.value = true
  loaded.value = true
  try {
    graph.value = (await engineClient.get<CausalGraphResponse>(`/v1/supervisor/causal-graph/${planId.value}`)).data
  } catch {
    graph.value = buildMockGraph(planId.value)
  } finally {
    loading.value = false
    await nextTick()
    initG6()
  }
}

async function initG6() {
  if (!g6Container.value) return
  if (g6Instance) {
    await g6Instance.destroy()
    g6Instance = null
  }
  const STATUS_COLORS: Record<string, string> = {
    completed: '#67c23a', success: '#67c23a',
    failed: '#f56c6c', error: '#f56c6c',
    running: '#409eff', executing: '#409eff',
    pending: '#909399', queued: '#909399',
    skipped: '#e6a23c', blocked: '#e6a23c',
  }
  const EDGE_STYLES: Record<string, any> = {
    depends_on: { lineWidth: 2, stroke: '#606266' },
    data_flow: { lineWidth: 2, stroke: '#409eff', lineDash: [4, 2] },
    control_flow: { lineWidth: 2, stroke: '#e6a23c' },
    fallback: { lineWidth: 2, stroke: '#f56c6c', lineDash: [2, 2] },
  }
  const nodeFill = (d: any) => STATUS_COLORS[(d.data?.status || '').toLowerCase()] || '#409eff'
  const getEdgeStyle = (e: any) => EDGE_STYLES[(e.data?.type || '').toLowerCase()] || EDGE_STYLES.depends_on

  const nodes = (graph.value.nodes || []).map((n: any, i: number) => ({
    id: String(n.id ?? n.node_id ?? i),
    data: {
      label: String(n.label ?? n.name ?? n.node_id ?? i).slice(0, 14),
      status: n.status ?? n.node_status ?? 'pending',
    },
  }))
  const edges = (graph.value.edges || []).map((e: any, i: number) => ({
    id: `e-${i}`,
    source: String(e.from_node ?? e.source ?? ''),
    target: String(e.to_node ?? e.target ?? ''),
    data: { type: e.edge_type ?? e.type ?? 'depends_on' },
  })).filter(e => e.source && e.target)
  if (!nodes.length) return
  const container = g6Container.value
  g6Instance = new G6Graph({
    container,
    width: container.clientWidth || canvasWidth,
    height: container.clientHeight || canvasHeight,
    autoFit: 'view',
    data: { nodes, edges },
    layout: { type: 'dagre', rankdir: 'LR', nodesep: 40, ranksep: 60 },
    node: {
      style: (d: any) => ({
        labelText: d.data?.label || d.id,
        labelPlacement: 'bottom',
        size: 44,
        fill: nodeFill(d),
        stroke: '#fff',
        lineWidth: 3,
      }),
      state: {
        hover: { lineWidth: 4, stroke: '#f56c6c', cursor: 'pointer' },
      },
    },
    edge: {
      style: (e: any) => ({
        endArrow: true,
        ...getEdgeStyle(e),
      }),
    },
    animation: false,
  })
  g6Instance.on('node:click', (evt: any) => {
    const item = evt.item
    if (!item) return
    const model = g6Instance?.getNodeData?.(item.id)
    console.log('[G6 Node Click]', model)
    alert(`Node: ${model?.id}\nStatus: ${model?.data?.status}\nLabel: ${model?.data?.label}`)
  })
  await g6Instance.render()
}

onMounted(() => {
  if (runId.value) loadFromRunId();
});

onBeforeUnmount(async () => {
  if (g6Instance) { await g6Instance.destroy(); g6Instance = null }
});

window.addEventListener('agentportcore:run-changed', (e: Event) => {
  const id = (e as CustomEvent).detail;
  if (id) { runId.value = id; }
});

window.addEventListener('agentportcore:loop-complete', () => {
  if (runId.value) loadFromRunId();
});
</script>

<style lang="scss" scoped>
.causal-graph-page { padding: 24px; height: 100%; overflow: auto; }
.header { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.header-actions { display: flex; gap: 8px; align-items: center; }
.loading-state { text-align: center; padding: 60px; color: #909399; }
.warnings { margin-bottom: 16px; }
.graph-canvas {
  background: #fafafa;
  border-radius: 8px;
  border: 1px solid #ebeef5;
  overflow: hidden;
  min-height: 500px;
  height: calc(100vh - 280px);
}
.causal-svg { display: block; }
.graph-node { cursor: pointer; transition: fill 0.2s; &:hover { fill: #66b1ff; } }
.legend-row {
  display: flex; align-items: center; gap: 8px; padding: 4px 0; font-size: 13px; color: #606266;
}
.legend-line { width: 24px; height: 3px; display: inline-block; }
.legend-line.solid { background: #909399; }
.legend-line.dashed { background: repeating-linear-gradient(90deg, #e6a23c 0 6px, transparent 6px 10px); }
.legend-line.causes { background: #409eff; }
.legend-line.fallback { background: #f56c6c; }
</style>