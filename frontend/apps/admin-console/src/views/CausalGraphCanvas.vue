<template>
  <div class="causal-graph-page">
    <el-card>
      <template #header>
        <div class="header">
          <span>CausalGraph Visualizer (Phase 16)</span>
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
            <div class="graph-canvas">
              <svg :width="canvasWidth" :height="canvasHeight" class="causal-svg">
                <defs>
                  <marker id="arrow" markerWidth="10" markerHeight="7" refX="9" refY="3.5" orient="auto">
                    <polygon points="0 0, 10 3.5, 0 7" fill="#909399" />
                  </marker>
                  <marker id="arrow-loop" markerWidth="10" markerHeight="7" refX="9" refY="3.5" orient="auto">
                    <polygon points="0 0, 10 3.5, 0 7" fill="#e6a23c" />
                  </marker>
                  <marker id="arrow-fallback" markerWidth="10" markerHeight="7" refX="9" refY="3.5" orient="auto">
                    <polygon points="0 0, 10 3.5, 0 7" fill="#f56c6c" />
                  </marker>
                  <marker id="arrow-causes" markerWidth="10" markerHeight="7" refX="9" refY="3.5" orient="auto">
                    <polygon points="0 0, 10 3.5, 0 7" fill="#409eff" />
                  </marker>
                </defs>

                <g v-for="edge in positionedEdges" :key="edge.key">
                  <path
                    :d="edge.path"
                    :stroke="edgeColor(edge.type)"
                    stroke-width="2"
                    fill="none"
                    :marker-end="edgeMarker(edge.type)"
                    :stroke-dasharray="edge.type === 'conditional_loop' ? '6 4' : 'none'"
                  />
                </g>

                <g v-for="node in positionedNodes" :key="node.id">
                  <circle
                    :cx="node.x"
                    :cy="node.y"
                    r="30"
                    :fill="node.fill"
                    stroke="#fff"
                    stroke-width="2"
                    class="graph-node"
                  />
                  <text :x="node.x" :y="node.y" text-anchor="middle" dominant-baseline="middle" font-size="11" fill="#fff">
                    {{ node.label }}
                  </text>
                </g>
              </svg>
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
import { ref, computed, watch, onMounted } from 'vue'
import { Search, Promotion } from '@element-plus/icons-vue'
import type { CausalGraphResponse } from "@agentportcore/engine-ui-kit"
import { engineClient } from "@agentportcore/shared-lib"

const runId = ref('')
watch(runId, (v) => {
  if (v.trim()) {
    // debounced auto-load
    if (loadTimer) clearTimeout(loadTimer)
    loadTimer = setTimeout(() => loadFromRunId(), 500)
  }
})
let loadTimer: any = null
const planId = ref('')
const loading = ref(false)
const loaded = ref(false)
const graph = ref<CausalGraphResponse>({ plan_id: '', nodes: [], edges: [], warnings: [] })

const canvasWidth = 700
const canvasHeight = 500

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

async function loadFromRunId() {
  if (!runId.value.trim()) return
  loading.value = true
  try {
    const bb: any = (await engineClient.get(`/v1/blackboard/${runId.value}`)).data
    const pid = bb?.plan_id?.value ?? bb?.data?.plan_id
    if (pid) {
      planId.value = pid
      await load()
    } else {
      graph.value = { plan_id: '', nodes: [], edges: [], warnings: ['No plan_id found in TieredBlackboard for this run'] }
      loaded.value = true
    }
  } catch {
    graph.value = { plan_id: '', nodes: [], edges: [], warnings: ['Failed to look up run → plan_id'] }
    loaded.value = true
  } finally {
    loading.value = false
  }
}

async function load() {
  if (!planId.value.trim()) return
  loading.value = true
  loaded.value = true
  try {
    graph.value = (await engineClient.get<CausalGraphResponse>(`/v1/supervisor/causal-graph/${planId.value}`)).data
  } catch {
    graph.value = { plan_id: planId.value, nodes: [], edges: [], warnings: ['Failed to load CausalGraph'] }
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  if (runId.value) loadFromRunId();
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
.causal-graph-page { padding: 24px; }
.header { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.header-actions { display: flex; gap: 8px; align-items: center; }
.loading-state { text-align: center; padding: 60px; color: #909399; }
.warnings { margin-bottom: 16px; }
.graph-canvas {
  background: #fafafa;
  border-radius: 8px;
  border: 1px solid #ebeef5;
  overflow: auto;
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