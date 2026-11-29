<script setup lang="ts">
import { ref, reactive, computed, onMounted, watch } from 'vue'
import { useFlowStore } from '../stores/flow'
import { ElMessage, ElMessageBox } from 'element-plus'
import type { FormInstance } from 'element-plus'
import { withAccessToken } from '@agentportcore/shared-lib'

const flowStore = useFlowStore()

interface FlowListItem {
  flow_id: string
  name: string
  version: string
  status?: string
}

const flowList = computed<FlowListItem[]>(() => {
  return (flowStore.flows as any[]).map(f => ({
    flow_id: String(f?.flow_id ?? ''),
    name: String(f?.name ?? ''),
    version: String(f?.version ?? ''),
    status: String(f?.status ?? 'draft'),
  }))
})

const NODE_TYPES = [
  { type: 'start', label: 'Start', color: '#22c55e', scope: 'outer' },
  { type: 'end', label: 'End', color: '#6b7280', scope: 'outer' },
  { type: 'plan', label: 'Plan', color: '#3b82f6', scope: 'outer' },
  { type: 'security_gate', label: 'Security Gate', color: '#f59e0b', scope: 'outer' },
  { type: 'approval', label: 'Approval', color: '#f97316', scope: 'outer' },
  { type: 'execute', label: 'Execute', color: '#8b5cf6', scope: 'outer' },
  { type: 'sla', label: 'SLA', color: '#ec4899', scope: 'outer' },
  { type: 'closure', label: 'Closure', color: '#14b8a6', scope: 'outer' },
  { type: 'agent', label: 'Agent', color: '#06b6d4', scope: 'kernel' },
  { type: 'code', label: 'Code', color: '#84cc16', scope: 'kernel' },
  { type: 'condition', label: 'Condition', color: '#a855f7', scope: 'kernel' },
  { type: 'parallel', label: 'Parallel', color: '#eab308', scope: 'kernel' },
  { type: 'loop', label: 'Loop', color: '#f43f5e', scope: 'kernel' },
  { type: 'subflow', label: 'Subflow', color: '#0ea5e9', scope: 'outer' },
]

interface FlowNode {
  node_id: string
  node_type: string
  label: string
  agent_slug?: string
  code_handler?: string
  condition_expr?: string
  parallel_node_ids?: string[]
  max_iterations?: number
  scope?: 'outer' | 'kernel'
  is_guardian?: boolean
  subflow_id?: string
  metadata?: Record<string, any>
  x: number
  y: number
}

interface FlowEdge {
  from_node: string
  to_node: string
  condition?: string
  fallback?: boolean
}

const nodes = ref<FlowNode[]>([])
const edges = ref<FlowEdge[]>([])
const selectedNodeId = ref<string | null>(null)
const selectedEdgeIdx = ref<number | null>(null)
const flowId = ref('')
const flowName = ref('')
const flowDescription = ref('')
const flowVersion = ref('1.0.0')
const startNodeId = ref('')
const endNodeId = ref('')
const saving = ref(false)
const running = ref(false)
const runResult = ref<any>(null)
const connecting = ref(false)
const connectFrom = ref<string | null>(null)
const tempLine = ref('')
const draggingType = ref<string | null>(null)
const canvasRef = ref<HTMLElement | null>(null)
const dragOffset = reactive({ x: 0, y: 0 })
const nodeStatus = ref<Record<string, 'pending' | 'running' | 'success' | 'error'>>({})
const nodeOutputs = ref<Record<string, any>>({})
let eventSource: EventSource | null = null

const selectedNode = computed(() => nodes.value.find(n => n.node_id === selectedNodeId.value))

const nodeTypeMap = computed(() => {
  const m: Record<string, typeof NODE_TYPES[number]> = {}
  NODE_TYPES.forEach(t => { m[t.type] = t })
  return m
})

function genNodeId(type: string): string {
  return `${type}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`
}

function addNode(type: string, x?: number, y?: number) {
  const meta = nodeTypeMap.value[type]
  if (!meta) return
  const node: FlowNode = {
    node_id: genNodeId(type),
    node_type: type,
    label: meta.label,
    scope: meta.scope as 'outer' | 'kernel',
    is_guardian: type === 'sla',
    x: x ?? 100 + Math.random() * 200,
    y: y ?? 100 + Math.random() * 150,
    metadata: {},
  }
  if (type === 'agent') node.agent_slug = ''
  if (type === 'code') node.code_handler = ''
  if (type === 'condition') node.condition_expr = ''
  if (type === 'parallel') node.parallel_node_ids = []
  if (type === 'loop') node.max_iterations = 3
  if (type === 'subflow') node.subflow_id = ''
  nodes.value.push(node)
  if (type === 'start' && !startNodeId.value) startNodeId.value = node.node_id
  if (type === 'end' && !endNodeId.value) endNodeId.value = node.node_id
  selectedNodeId.value = node.node_id
}

function removeNode(nodeId: string) {
  nodes.value = nodes.value.filter(n => n.node_id !== nodeId)
  edges.value = edges.value.filter(e => e.from_node !== nodeId && e.to_node !== nodeId)
  if (startNodeId.value === nodeId) startNodeId.value = ''
  if (endNodeId.value === nodeId) endNodeId.value = ''
  if (selectedNodeId.value === nodeId) selectedNodeId.value = null
}

function removeEdge(idx: number) {
  edges.value.splice(idx, 1)
  if (selectedEdgeIdx.value === idx) selectedEdgeIdx.value = null
}

function edgePath(edge: FlowEdge): string {
  const from = nodes.value.find(n => n.node_id === edge.from_node)
  const to = nodes.value.find(n => n.node_id === edge.to_node)
  if (!from || !to) return ''
  return `M ${from.x + 60} ${from.y + 20} L ${to.x} ${to.y + 20}`
}

function startConnect(e: MouseEvent, nodeId: string) {
  e.stopPropagation()
  e.preventDefault()
  connecting.value = true
  connectFrom.value = nodeId
  updateTempLine(e)
  document.addEventListener('mousemove', onConnectMove)
  document.addEventListener('mouseup', onConnectUp)
}

function onConnectMove(e: MouseEvent) {
  updateTempLine(e)
}

function updateTempLine(e: MouseEvent) {
  if (!canvasRef.value || !connectFrom.value) return
  const rect = canvasRef.value.getBoundingClientRect()
  const mx = e.clientX - rect.left
  const my = e.clientY - rect.top
  const from = nodes.value.find(n => n.node_id === connectFrom.value)
  if (from) {
    tempLine.value = `M ${from.x + 60} ${from.y + 20} L ${mx} ${my}`
  }
}

function onConnectUp(e: MouseEvent) {
  document.removeEventListener('mousemove', onConnectMove)
  document.removeEventListener('mouseup', onConnectUp)
  if (connectFrom.value) {
    const target = e.target as HTMLElement
    const nodeEl = target.closest('.flow-node')
    if (nodeEl) {
      const nodeId = nodeEl.getAttribute('data-node-id')
      if (nodeId && nodeId !== connectFrom.value) {
        const exists = edges.value.some(ed => ed.from_node === connectFrom.value && ed.to_node === nodeId)
        if (!exists) {
          edges.value.push({ from_node: connectFrom.value, to_node: nodeId })
        }
      }
    }
  }
  connecting.value = false
  connectFrom.value = null
  tempLine.value = ''
}

function cancelConnect() {
  connecting.value = false
  connectFrom.value = null
  tempLine.value = ''
}

function onCanvasDrop(e: DragEvent) {
  e.preventDefault()
  const type = draggingType.value
  if (!type || !canvasRef.value) return
  const rect = canvasRef.value.getBoundingClientRect()
  const x = e.clientX - rect.left
  const y = e.clientY - rect.top
  addNode(type, x, y)
  draggingType.value = null
}

function onCanvasDragOver(e: DragEvent) {
  e.preventDefault()
}

function onNodeMouseDown(e: MouseEvent, node: FlowNode) {
  if ((e.target as HTMLElement).closest('.node-port')) return
  selectedNodeId.value = node.node_id
  selectedEdgeIdx.value = null
  const startX = e.clientX
  const startY = e.clientY
  const startNodeX = node.x
  const startNodeY = node.y

  function onMove(ev: MouseEvent) {
    node.x = startNodeX + (ev.clientX - startX)
    node.y = startNodeY + (ev.clientY - startY)
  }
  function onUp() {
    document.removeEventListener('mousemove', onMove)
    document.removeEventListener('mouseup', onUp)
  }
  document.addEventListener('mousemove', onMove)
  document.addEventListener('mouseup', onUp)
}

const validationErrors = computed<string[]>(() => {
  const errs: string[] = []
  const ids = new Set(nodes.value.map(n => n.node_id))
  if (!startNodeId.value) errs.push('缺少 start 节点')
  if (!endNodeId.value) errs.push('缺少 end 节点')
  if (startNodeId.value && !ids.has(startNodeId.value)) errs.push('start_node_id 引用不存在的节点')
  if (endNodeId.value && !ids.has(endNodeId.value)) errs.push('end_node_id 引用不存在的节点')
  for (const e of edges.value) {
    if (!ids.has(e.from_node)) errs.push(`边的起点 ${e.from_node} 不存在`)
    if (!ids.has(e.to_node)) errs.push(`边的终点 ${e.to_node} 不存在`)
  }
  const startEdges = edges.value.filter(e => e.from_node === startNodeId.value)
  if (startNodeId.value && startEdges.length === 0) errs.push('start 节点没有出边')
  const endInEdges = edges.value.filter(e => e.to_node === endNodeId.value)
  if (endNodeId.value && endInEdges.length === 0) errs.push('end 节点没有入边')
  const inDegree: Record<string, number> = {}
  nodes.value.forEach(n => { inDegree[n.node_id] = 0 })
  edges.value.forEach(e => { inDegree[e.to_node] = (inDegree[e.to_node] || 0) + 1 })
  nodes.value.forEach(n => {
    if (n.node_id !== startNodeId.value && inDegree[n.node_id] === 0) {
      errs.push(`节点 ${n.node_id} (${n.label}) 没有入边，无法到达`)
    }
  })
  const guardianIds = new Set(nodes.value.filter(n => n.is_guardian).map(n => n.node_id))
  for (const e of edges.value) {
    if (guardianIds.has(e.from_node)) {
      errs.push(`守护节点 ${e.from_node} 不能作为边的起点`)
    }
    if (guardianIds.has(e.to_node)) {
      errs.push(`守护节点 ${e.to_node} 不能作为边的终点`)
    }
  }
  return errs
})

const isValid = computed(() => validationErrors.value.length === 0)

function buildPayload() {
  return {
    flow_id: flowId.value,
    name: flowName.value,
    description: flowDescription.value,
    version: flowVersion.value,
    start_node_id: startNodeId.value,
    end_node_id: endNodeId.value,
    nodes: nodes.value.map(n => ({
      node_id: n.node_id,
      node_type: n.node_type,
      label: n.label,
      agent_slug: n.agent_slug,
      code_handler: n.code_handler,
      condition_expr: n.condition_expr,
      parallel_node_ids: n.parallel_node_ids,
      max_iterations: n.max_iterations,
      scope: n.scope || 'kernel',
      is_guardian: n.is_guardian || false,
      subflow_id: n.subflow_id,
      metadata: n.metadata,
    })),
    edges: edges.value.map(e => ({
      from_node: e.from_node,
      to_node: e.to_node,
      condition: e.condition,
      fallback: e.fallback,
    })),
  }
}

async function saveFlow(publish: boolean = false) {
  if (!flowId.value.trim()) {
    ElMessage.warning('请填写 Flow ID')
    return
  }
  if (!isValid.value) {
    ElMessage.warning('流程存在校验错误，请先修复')
    return
  }
  saving.value = true
  try {
    const payload = buildPayload()
    const existing = flowList.value.find(f => f.flow_id === flowId.value)
    let resp
    if (existing) {
      resp = await flowApiUpdate(flowId.value, payload)
    } else {
      resp = await flowStore.create(payload)
    }
    if (resp?.created || resp?.flow_id) {
      if (publish) {
        const pubOk = await flowStore.publish(flowId.value, flowVersion.value)
        if (pubOk) {
          ElMessage.success('Flow 已发布')
        } else {
          ElMessage.warning('Flow 已保存，但发布失败')
        }
      } else {
        ElMessage.success('Flow 已保存 (draft)')
      }
      await flowStore.fetchAll()
    } else {
      ElMessage.error(`保存失败: ${resp?.validation_errors?.join('; ') || '未知错误'}`)
    }
  } catch (e: any) {
    ElMessage.error(`保存异常: ${e?.message || e}`)
  } finally {
    saving.value = false
  }
}

async function flowApiUpdate(flowId: string, req: any) {
  const { flowApi } = await import('@agentportcore/shared-lib')
  return flowApi.update(flowId, req)
}

async function runFlow() {
  if (!flowId.value.trim()) {
    ElMessage.warning('请填写 Flow ID')
    return
  }
  const existing = flowList.value.find(f => f.flow_id === flowId.value)
  if (!existing) {
    ElMessage.warning('请先保存 Flow 再运行')
    return
  }
  if (existing.status !== 'published') {
    ElMessage.warning('仅已发布的 Flow 可运行')
    return
  }
  running.value = true
  runResult.value = null
  nodeStatus.value = {}
  nodeOutputs.value = {}
  nodes.value.forEach(n => { nodeStatus.value[n.node_id] = 'pending' })

  if (eventSource) {
    eventSource.close()
    eventSource = null
  }

  try {
    const resp = await flowStore.run(flowId.value, { initial_input: { query: '从前端运行', user_id: 'frontend_user' } })
    runResult.value = resp

    const runId = resp?.node_results?.trigger?.output?.run_id
    if (runId) {
      subscribeEvents(runId)
    }

    if (resp?.success) {
      ElMessage.success('Flow 运行成功')
    } else {
      ElMessage.error(`Flow 运行失败: ${resp?.error_message || '未知错误'}`)
    }
  } catch (e: any) {
    ElMessage.error(`运行异常: ${e?.message || e}`)
  } finally {
    running.value = false
  }
}

function subscribeEvents(runId: string) {
  const baseUrl = (import.meta as any).env?.VITE_ENGINE_API_BASE || ''
  const url = withAccessToken(`${baseUrl}/v1/runs/${runId}/events?resume_from_seq=0`)
  eventSource = new EventSource(url)

  eventSource.onmessage = (ev) => {
    try {
      const data = JSON.parse(ev.data)
      const eventType = data.event_type
      const payload = data.payload || {}

      if (eventType === 'flow_node_started') {
        nodeStatus.value[payload.node_id] = 'running'
      } else if (eventType === 'flow_node_completed') {
        nodeStatus.value[payload.node_id] = 'success'
        nodeOutputs.value[payload.node_id] = payload.output
      } else if (eventType === 'flow_node_failed') {
        nodeStatus.value[payload.node_id] = 'error'
      } else if (eventType === 'flow_completed' || eventType === 'flow_failed') {
        setTimeout(() => {
          if (eventSource) {
            eventSource.close()
            eventSource = null
          }
        }, 500)
      }
    } catch {
      // ignore parse errors
    }
  }

  eventSource.onerror = () => {
    if (eventSource) {
      eventSource.close()
      eventSource = null
    }
  }
}

function loadFlow(flow: any) {
  flowId.value = flow.flow_id
  flowName.value = flow.name || ''
  flowDescription.value = flow.description || ''
  flowVersion.value = flow.version || '1.0.0'
  startNodeId.value = flow.start_node_id || ''
  endNodeId.value = flow.end_node_id || ''
  nodes.value = (flow.nodes || []).map((n: any, i: number) => ({
    ...n,
    scope: n.scope || nodeTypeMap.value[n.node_type]?.scope || 'kernel',
    is_guardian: n.is_guardian ?? false,
    x: 100 + (i % 4) * 180,
    y: 100 + Math.floor(i / 4) * 120,
  }))
  edges.value = (flow.edges || []).map((e: any) => ({ ...e }))
  selectedNodeId.value = null
  selectedEdgeIdx.value = null
}

async function handleFlowSelect(flowId: string) {
  await flowStore.fetchById(flowId)
  if (flowStore.currentFlow) {
    loadFlow(flowStore.currentFlow)
  }
}

function clearCanvas() {
  nodes.value = []
  edges.value = []
  selectedNodeId.value = null
  selectedEdgeIdx.value = null
  startNodeId.value = ''
  endNodeId.value = ''
}

function newFlow() {
  clearCanvas()
  flowId.value = ''
  flowName.value = ''
  flowDescription.value = ''
  flowVersion.value = '1.0.0'
}

const importFileRef = ref<HTMLInputElement | null>(null)

function exportJson() {
  const payload = buildPayload()
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${flowId.value || 'flow'}_${flowVersion.value || '1.0.0'}.json`
  a.click()
  URL.revokeObjectURL(url)
  ElMessage.success('已导出 JSON')
}

function importJson() {
  importFileRef.value?.click()
}

function onImportFile(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  const reader = new FileReader()
  reader.onload = () => {
    try {
      const data = JSON.parse(reader.result as string)
      loadFlow(data)
      ElMessage.success('已导入 JSON')
    } catch (err) {
      ElMessage.error('JSON 解析失败: ' + (err as Error).message)
    }
  }
  reader.readAsText(file)
  if (importFileRef.value) importFileRef.value.value = ''
}

onMounted(async () => {
  await flowStore.fetchAll()
})
</script>

<template>
  <div class="workflow-designer">
    <div class="toolbar">
      <el-input v-model="flowId" placeholder="Flow ID" style="width: 160px" />
      <el-input v-model="flowName" placeholder="Flow Name" style="width: 160px" />
      <el-input v-model="flowDescription" placeholder="Description" style="width: 200px" />
      <el-input v-model="flowVersion" placeholder="Version" style="width: 100px" />
      <el-button @click="newFlow">新建</el-button>
      <el-button type="primary" :loading="saving" @click="saveFlow(false)">保存</el-button>
      <el-button type="success" :loading="saving" @click="saveFlow(true)">发布</el-button>
      <el-button type="warning" :loading="running" @click="runFlow">运行</el-button>
      <el-button @click="exportJson">导出 JSON</el-button>
      <el-button @click="importJson">导入 JSON</el-button>
      <input ref="importFileRef" type="file" accept=".json" style="display:none" @change="onImportFile" />
    </div>

    <div v-if="runResult" class="run-result-panel">
      <div class="run-result-header">
        <span>运行结果</span>
        <el-button size="small" text @click="runResult = null">关闭</el-button>
      </div>
      <pre class="run-result-content">{{ JSON.stringify(runResult, null, 2) }}</pre>
    </div>

    <div class="designer-body">
      <div class="node-palette">
        <div class="palette-title">节点面板</div>
        <div
          v-for="t in NODE_TYPES"
          :key="t.type"
          class="palette-item"
          :style="{ borderLeftColor: t.color }"
          draggable="true"
          @dragstart="draggingType = t.type"
          @dragend="draggingType = null"
          @click="addNode(t.type)"
        >
          <span class="palette-label">{{ t.label }}</span>
          <span class="palette-scope">{{ t.scope }}</span>
        </div>
      </div>

      <div
        ref="canvasRef"
        class="canvas"
        @drop="onCanvasDrop"
        @dragover="onCanvasDragOver"
        @click="cancelConnect"
      >
        <svg class="edge-svg">
          <defs>
            <marker id="arrow" markerWidth="10" markerHeight="7" refX="9" refY="3.5" orient="auto">
              <polygon points="0 0, 10 3.5, 0 7" fill="#64748b" />
            </marker>
          </defs>
          <path
            v-for="(edge, idx) in edges"
            :key="idx"
            :d="edgePath(edge)"
            stroke="#64748b"
            stroke-width="2"
            fill="none"
            marker-end="url(#arrow)"
            :class="{ selected: selectedEdgeIdx === idx }"
            @click.stop="selectedEdgeIdx = idx; selectedNodeId = null"
          />
          <path
            v-if="tempLine"
            :d="tempLine"
            stroke="#3b82f6"
            stroke-width="2"
            stroke-dasharray="5,3"
            fill="none"
          />
        </svg>

        <div
          v-for="node in nodes"
          :key="node.node_id"
          class="flow-node"
          :data-node-id="node.node_id"
          :class="{ selected: selectedNodeId === node.node_id, connecting: connectFrom === node.node_id }"
          :style="{ left: node.x + 'px', top: node.y + 'px', borderColor: nodeTypeMap[node.node_type]?.color }"
          @mousedown="onNodeMouseDown($event, node)"
          @click.stop="selectedNodeId = node.node_id; selectedEdgeIdx = null"
        >
          <div class="node-header" :style="{ background: nodeTypeMap[node.node_type]?.color }">
            {{ node.label }}
            <span v-if="nodeStatus[node.node_id]" class="node-status-badge" :class="nodeStatus[node.node_id]">
              {{ nodeStatus[node.node_id] === 'running' ? '⏳' : nodeStatus[node.node_id] === 'success' ? '✓' : nodeStatus[node.node_id] === 'error' ? '✗' : '' }}
            </span>
          </div>
          <div class="node-body">
            <div class="node-id">{{ node.node_id }}</div>
            <div v-if="node.agent_slug" class="node-agent">🤖 {{ node.agent_slug }}</div>
            <div v-if="node.subflow_id" class="node-subflow">🔀 {{ node.subflow_id }}</div>
            <div class="node-meta">
              <span class="scope-tag" :class="node.scope">{{ node.scope || 'kernel' }}</span>
              <span v-if="node.is_guardian" class="guardian-tag">🛡</span>
            </div>
          </div>
          <div class="node-port port-out" @mousedown="startConnect($event, node.node_id)" title="按住拖到目标节点连线"></div>
          <div class="node-port port-in" title="入端口"></div>
          <button class="node-delete" @click.stop="removeNode(node.node_id)">×</button>
        </div>

        <div v-if="nodes.length === 0" class="canvas-hint">
          从左侧拖拽节点到此处，或点击节点添加
        </div>
      </div>

      <div class="property-panel">
        <div class="panel-section">
          <div class="panel-title">流程列表</div>
          <div class="flow-list">
            <div
              v-for="f in flowList"
              :key="f.flow_id"
              class="flow-item"
              @click="handleFlowSelect(f.flow_id)"
            >
              <div class="flow-item-name">
                {{ f.name || f.flow_id }}
                <el-tag
                  :type="f.status === 'published' ? 'success' : 'info'"
                  size="small"
                  effect="plain"
                  style="margin-left: 4px"
                >{{ f.status || 'draft' }}</el-tag>
              </div>
              <div class="flow-item-meta">{{ f.flow_id }} v{{ f.version }}</div>
            </div>
            <div v-if="flowList.length === 0" class="empty-hint">暂无流程</div>
          </div>
        </div>

        <div class="panel-section" v-if="selectedNode">
          <div class="panel-title">节点属性</div>
          <el-form label-width="90px" size="small">
            <el-form-item label="节点ID">
              <el-input v-model="selectedNode.node_id" />
            </el-form-item>
            <el-form-item label="标签">
              <el-input v-model="selectedNode.label" />
            </el-form-item>
            <el-form-item v-if="selectedNode.node_type === 'agent'" label="Agent">
              <el-input v-model="selectedNode.agent_slug" placeholder="agent_slug" />
            </el-form-item>
            <el-form-item v-if="selectedNode.node_type === 'code'" label="处理器">
              <el-input v-model="selectedNode.code_handler" placeholder="code_handler" />
            </el-form-item>
            <el-form-item v-if="selectedNode.node_type === 'condition'" label="条件">
              <el-input v-model="selectedNode.condition_expr" placeholder="condition_expr" />
            </el-form-item>
            <el-form-item v-if="selectedNode.node_type === 'loop'" label="最大迭代">
              <el-input-number v-model="selectedNode.max_iterations" :min="1" :max="100" />
            </el-form-item>
            <el-form-item v-if="selectedNode.node_type === 'subflow'" label="子流程ID">
              <el-input v-model="selectedNode.subflow_id" placeholder="subflow flow_id" />
            </el-form-item>
            <el-form-item label="作用域">
              <el-select v-model="selectedNode.scope" style="width: 100%">
                <el-option label="outer (外壳)" value="outer" />
                <el-option label="kernel (内核)" value="kernel" />
              </el-select>
            </el-form-item>
            <el-form-item label="守护节点">
              <el-switch v-model="selectedNode.is_guardian" />
            </el-form-item>
            <el-form-item label="设为起点">
              <el-switch v-model="startNodeId" :active-value="selectedNode.node_id" inactive-value="" />
            </el-form-item>
            <el-form-item label="设为终点">
              <el-switch v-model="endNodeId" :active-value="selectedNode.node_id" inactive-value="" />
            </el-form-item>
          </el-form>
        </div>

        <div class="panel-section" v-if="selectedEdgeIdx !== null && edges[selectedEdgeIdx]">
          <div class="panel-title">边属性</div>
          <el-form label-width="90px" size="small">
            <el-form-item label="条件">
              <el-input v-model="edges[selectedEdgeIdx as number].condition" placeholder="condition" />
            </el-form-item>
            <el-form-item label="Fallback">
              <el-switch v-model="edges[selectedEdgeIdx as number].fallback" />
            </el-form-item>
            <el-button type="danger" size="small" @click="removeEdge(selectedEdgeIdx as number)">删除边</el-button>
          </el-form>
        </div>

        <div class="panel-section">
          <div class="panel-title">实时校验</div>
          <div v-if="isValid" class="validation-ok">✓ 流程校验通过</div>
          <ul v-else class="validation-errors">
            <li v-for="(err, i) in validationErrors" :key="i">{{ err }}</li>
          </ul>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.workflow-designer {
  height: calc(100vh - 100px);
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  background: #f8fafc;
}
.toolbar {
  display: flex;
  gap: 8px;
  padding: 10px;
  background: #fff;
  border-radius: 8px;
  box-shadow: 0 1px 3px rgba(0,0,0,0.08);
}
.run-result-panel {
  background: #fff;
  border-radius: 8px;
  box-shadow: 0 1px 3px rgba(0,0,0,0.08);
  max-height: 240px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
.run-result-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 8px 12px;
  border-bottom: 1px solid #e5e7eb;
  font-weight: 600;
}
.run-result-content {
  margin: 0;
  padding: 12px;
  overflow: auto;
  font-size: 12px;
  line-height: 1.5;
  color: #374151;
  max-height: 200px;
}
.designer-body {
  flex: 1;
  display: flex;
  gap: 8px;
  overflow: hidden;
}
.node-palette {
  width: 160px;
  background: #fff;
  border-radius: 8px;
  padding: 10px;
  overflow-y: auto;
  box-shadow: 0 1px 3px rgba(0,0,0,0.08);
}
.palette-title {
  font-weight: 600;
  font-size: 13px;
  margin-bottom: 8px;
  color: #334155;
}
.palette-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 6px 8px;
  margin-bottom: 4px;
  border-left: 3px solid #94a3b8;
  border-radius: 4px;
  background: #f1f5f9;
  cursor: grab;
  font-size: 12px;
  user-select: none;
}
.palette-item:hover {
  background: #e2e8f0;
}
.palette-scope {
  font-size: 10px;
  color: #64748b;
  padding: 1px 4px;
  background: #e2e8f0;
  border-radius: 3px;
}
.canvas {
  flex: 1;
  position: relative;
  background: #fff;
  border-radius: 8px;
  overflow: hidden;
  box-shadow: 0 1px 3px rgba(0,0,0,0.08);
  background-image: radial-gradient(circle, #e2e8f0 1px, transparent 1px);
  background-size: 20px 20px;
}
.canvas-hint {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  color: #94a3b8;
  font-size: 14px;
}
.edge-svg {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
}
.edge-svg path {
  pointer-events: stroke;
  cursor: pointer;
}
.edge-svg path.selected {
  stroke: #3b82f6;
  stroke-width: 3;
}
.flow-node {
  position: absolute;
  width: 120px;
  background: #fff;
  border: 2px solid #94a3b8;
  border-radius: 6px;
  box-shadow: 0 2px 4px rgba(0,0,0,0.1);
  cursor: move;
  user-select: none;
}
.flow-node.selected {
  box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.3);
}
.flow-node.connecting {
  box-shadow: 0 0 0 3px rgba(245, 158, 11, 0.4);
}
.node-header {
  padding: 4px 8px;
  color: #fff;
  font-size: 12px;
  font-weight: 600;
  border-radius: 4px 4px 0 0;
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.node-status-badge {
  font-size: 10px;
  width: 16px;
  height: 16px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  background: rgba(255,255,255,0.3);
}
.node-status-badge.running {
  background: rgba(251, 191, 36, 0.9);
  animation: pulse 1s infinite;
}
.node-status-badge.success { background: rgba(34, 197, 94, 0.9); }
.node-status-badge.error { background: rgba(239, 68, 68, 0.9); }
@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.5; }
}
.node-body {
  padding: 6px 8px;
  font-size: 11px;
  color: #475569;
}
.node-id {
  font-family: monospace;
  color: #64748b;
  word-break: break-all;
}
.node-agent {
  margin-top: 2px;
  color: #0f172a;
}
.node-subflow {
  margin-top: 2px;
  color: #0ea5e9;
  font-size: 10px;
}
.node-meta {
  margin-top: 3px;
  display: flex;
  gap: 3px;
  align-items: center;
}
.scope-tag {
  font-size: 9px;
  padding: 1px 4px;
  border-radius: 3px;
  font-weight: 600;
}
.scope-tag.outer {
  background: #dbeafe;
  color: #1d4ed8;
}
.scope-tag.kernel {
  background: #fef3c7;
  color: #b45309;
}
.guardian-tag {
  font-size: 10px;
}
.node-port {
  position: absolute;
  width: 12px;
  height: 12px;
  border-radius: 50%;
  background: #3b82f6;
  border: 2px solid #fff;
  cursor: pointer;
}
.port-out {
  right: -6px;
  top: 50%;
  transform: translateY(-50%);
}
.port-in {
  left: -6px;
  top: 50%;
  transform: translateY(-50%);
  background: #22c55e;
}
.node-delete {
  position: absolute;
  top: -8px;
  right: -8px;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: #ef4444;
  color: #fff;
  border: none;
  cursor: pointer;
  font-size: 12px;
  line-height: 1;
  display: none;
}
.flow-node:hover .node-delete {
  display: block;
}
.property-panel {
  width: 260px;
  background: #fff;
  border-radius: 8px;
  padding: 10px;
  overflow-y: auto;
  box-shadow: 0 1px 3px rgba(0,0,0,0.08);
}
.panel-section {
  margin-bottom: 16px;
}
.panel-title {
  font-weight: 600;
  font-size: 13px;
  margin-bottom: 8px;
  color: #334155;
  padding-bottom: 4px;
  border-bottom: 1px solid #e2e8f0;
}
.flow-list {
  max-height: 180px;
  overflow-y: auto;
}
.flow-item {
  padding: 6px 8px;
  border-radius: 4px;
  cursor: pointer;
  margin-bottom: 2px;
}
.flow-item:hover {
  background: #f1f5f9;
}
.flow-item-name {
  font-size: 13px;
  color: #0f172a;
}
.flow-item-meta {
  font-size: 11px;
  color: #64748b;
}
.empty-hint {
  color: #94a3b8;
  font-size: 12px;
  text-align: center;
  padding: 12px;
}
.validation-ok {
  color: #22c55e;
  font-size: 13px;
}
.validation-errors {
  list-style: none;
  padding: 0;
  margin: 0;
}
.validation-errors li {
  color: #ef4444;
  font-size: 12px;
  padding: 2px 0;
}
</style>