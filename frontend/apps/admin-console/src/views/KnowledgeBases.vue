<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { knowledgeApi } from '@agentportcore/shared-lib'
import type { KnowledgeBase, KnowledgeFile, KnowledgeIngestTask } from '@agentportcore/shared-lib'

const loading = ref(false)
const kbs = ref<KnowledgeBase[]>([])
const selectedKbId = ref<string | null>(null)

const showCreateDialog = ref(false)
const createForm = ref({
  name: '',
  description: '',
  chunk_size: 512,
  chunk_overlap: 64,
  chunking_strategy: 'recursive' as string,
  embedding_model: 'text-embedding-3-small',
  retrieval_strategy: 'hybrid_rerank' as string,
  reranker_enabled: false,
  reranker_model: 'bge-reranker-v2-m3',
})
const createSubmitting = ref(false)

const showEditDialog = ref(false)
const editForm = ref({
  name: '',
  description: '',
  chunk_size: 512,
  chunk_overlap: 64,
  chunking_strategy: 'recursive' as string,
  embedding_model: 'text-embedding-3-small',
  retrieval_strategy: 'hybrid_rerank' as string,
  reranker_enabled: false,
  reranker_model: 'bge-reranker-v2-m3',
})
const editSubmitting = ref(false)
const editingKbId = ref<string | null>(null)

const retrievalStrategyOptions = [
  { label: '向量检索 (vector)', value: 'vector' },
  { label: 'BM25 稀疏 (bm25)', value: 'bm25' },
  { label: '混合检索 (hybrid)', value: 'hybrid' },
  { label: '混合+Rerank (hybrid_rerank)', value: 'hybrid_rerank' },
  { label: '知识图谱 (graph)', value: 'graph' },
  { label: '图谱+混合 (hybrid_graph)', value: 'hybrid_graph' },
]
const chunkingStrategyOptions = [
  { label: '递归分块 (recursive)', value: 'recursive' },
  { label: '语义分块 (semantic)', value: 'semantic' },
  { label: '分隔符分块 (separator)', value: 'separator' },
  { label: '父子块 (parent_child)', value: 'parent_child' },
  { label: 'RAGFlow 语义 (ragflow_semantic)', value: 'ragflow_semantic' },
]
const embeddingModelOptions = [
  { label: 'text-embedding-3-small (OpenAI, 1536维)', value: 'text-embedding-3-small' },
  { label: 'text-embedding-3-large (OpenAI, 3072维)', value: 'text-embedding-3-large' },
  { label: 'bge-m3 (开源, 1024维)', value: 'bge-m3' },
  { label: 'bge-large-zh-v1.5 (开源中文, 1024维)', value: 'bge-large-zh-v1.5' },
]

const showChunksDialog = ref(false)
const chunksDialogLoading = ref(false)
const chunksFileId = ref<string | null>(null)
const chunks = ref<Array<{
  id: string; kb_id: string; file_id: string | null; content: string;
  chunk_index: number | null; metadata: Record<string, any>; version: number;
  created_at: string; updated_at: string;
}>>([])
const editingChunkId = ref<string | null>(null)
const editingChunkContent = ref('')
const showChunkVersionsDialog = ref(false)
const chunkVersions = ref<Array<{
  id: string; chunk_id: string; version: number; content: string;
  metadata_snapshot?: Record<string, any>; created_at: string;
}>>([])
const chunkVersionsLoading = ref(false)
const chunkVersionsForId = ref<string | null>(null)

interface KBFolder { id: string; name: string; parent_id?: string | null; file_count?: number; created_at?: string }
interface FlatRow extends KnowledgeFile {
  _level: number
  _hasChildren: boolean
}

const treeData = ref<KnowledgeFile[]>([])
const treeLoading = ref(false)
const selectedNodeId = ref<string | null>(null)
const expandedKeys = ref<Set<string>>(new Set())
const showCreateFolderDialog = ref(false)
const createFolderName = ref('')
const createFolderParentId = ref<string | null>(null)
const createFolderParentName = ref<string>('根目录')
const showFolderTreeDialog = ref(false)

function _findNode(id: string, nodes: KnowledgeFile[]): KnowledgeFile | null {
  for (const n of nodes) {
    if (n.id === id) return n
    if (n.children?.length) {
      const hit = _findNode(id, n.children)
      if (hit) return hit
    }
  }
  return null
}
function _findAncestors(id: string, nodes: KnowledgeFile[], trail: KnowledgeFile[] = []): KnowledgeFile[] | null {
  for (const n of nodes) {
    const next = [...trail, n]
    if (n.id === id) return next
    if (n.children?.length) {
      const hit = _findAncestors(id, n.children, next)
      if (hit) return hit
    }
  }
  return null
}

function flattenTree(nodes: KnowledgeFile[], level = 0, seen: Set<string> = new Set()): FlatRow[] {
  const out: FlatRow[] = []
  for (const n of nodes) {
    if (seen.has(n.id)) continue
    seen.add(n.id)
    const { children: _omit, ...rest } = n as any
    out.push({ ...rest, _level: level, _hasChildren: !!(n.children && n.children.length > 0) })
    if (n.children?.length) {
      out.push(...flattenTree(n.children, level + 1, seen))
    }
  }
  return out
}

const flatRows = computed(() => flattenTree(treeData.value))

const visibleRows = computed<FlatRow[]>(() => {
  const rows = flatRows.value
  const result: FlatRow[] = []
  const flatMap = new Map(rows.map(r => [r.id, r]))
  const pushed = new Set<string>()
  for (const row of rows) {
    if (pushed.has(row.id)) continue
    if (row._level === 0) {
      result.push(row)
      pushed.add(row.id)
      continue
    }
    let curParentId: string | null | undefined = row.parent_id
    let visible = true
    while (curParentId) {
      const parent = flatMap.get(curParentId)
      if (!parent) { visible = false; break }
      if (!expandedKeys.value.has(parent.id)) { visible = false; break }
      curParentId = parent.parent_id
    }
    if (visible) { result.push(row); pushed.add(row.id) }
  }
  const final = new Map<string, FlatRow>()
  for (const r of result) if (!final.has(r.id)) final.set(r.id, r)
  return [...final.values()]
})

function toggleExpand(id: string) {
  const s = new Set(expandedKeys.value)
  if (s.has(id)) s.delete(id)
  else s.add(id)
  expandedKeys.value = s
}

const currentBreadcrumb = computed(() => {
  if (!selectedNodeId.value) return [] as KnowledgeFile[]
  return _findAncestors(selectedNodeId.value, treeData.value) || []
})
const currentFolderId = computed(() => selectedNodeId.value)

function enterFolder(row: KnowledgeFile | null) {
  if (!row) {
    selectedNodeId.value = null
    expandedKeys.value = new Set(treeData.value.filter(n => n.is_folder).map(n => n.id))
    return
  }
  if (!row.is_folder) return
  selectedNodeId.value = row.id
  const ancestors = _findAncestors(row.id, treeData.value) || []
  expandedKeys.value = new Set([...ancestors.map(a => a.id), row.id])
}

const showIngestQueueDialog = ref(false)
const ingestQueueSubmitting = ref(false)
const ingestQueueForm = ref<{ file_path: string; chunking_strategy: string }>({ file_path: '', chunking_strategy: '' })

const showGraphExtractDialog = ref(false)
const graphExtractSubmitting = ref(false)
const graphExtractForm = ref<{ source: 'text' | 'file'; text: string; file_path: string }>({ source: 'text', text: '', file_path: '' })

const showReindexProgressDialog = ref(false)
const reindexPollingTaskId = ref<string | null>(null)
const reindexPollingState = ref<{ status: string; progress?: number; updated_chunks?: number; updated_edges?: number; new_embedding_model?: string; message?: string }>({ status: '' })

const stats = ref<{ kb_count?: number; total_chunks?: number; total_files?: number }>({})
const statsLoading = ref(false)

const showCreateChunkDialog = ref(false)
const createChunkContent = ref('')
const createChunkMetadata = ref('')

const showWebhookDialog = ref(false)
const webhookPayload = ref('')
const webhookSubmitting = ref(false)
const webhookResult = ref<any>(null)

const tasks = ref<KnowledgeIngestTask[]>([])
const tasksLoading = ref(false)

const rootInputRef = ref<HTMLInputElement | null>(null)
const rowInputRefs = ref<Record<string, HTMLInputElement | null>>({})
const uploadingFolderId = ref<string | null>(null)
const dragOverRowId = ref<string | null>(null)
const canWrite = ref(false)

const ACCEPTED_MIME = '.pdf,.docx,.doc,.md,.markdown,.txt,.html,.htm,.csv,.json,.jsonl,.xlsx,.xls,.pptx,.ppt,.epub,.png,.jpg,.jpeg,.webp,.gif,.bmp,.tiff,.tif,.heic,.mp3,.wav,.ogg,.flac,.m4a,.aac,.opus,.webm,.mp4,.mov,.avi,.mkv,.m4v'

const showUrlDialog = ref(false)
const urlForm = ref({ url: '', urls: '', chunking_strategy: '' })
const urlSubmitting = ref(false)

const showPreviewDialog = ref(false)
const previewLoading = ref(false)
const previewResult = ref<{
  kb_id: string; file_id: string; filename: string; content_type: string;
  file_size: number | null; chunk_count: number | null; source_path: string;
  supported: boolean; preview_type: 'text' | 'binary' | 'none'; message: string | null;
  content?: string; data_uri?: string; media_type?: string; truncated?: boolean;
} | null>(null)

interface GraphNode { id: string; name: string; type?: string; x?: number; y?: number }
interface GraphEdge { source: string; target: string; type?: string }
const showGraphDialog = ref(false)
const graphLoading = ref(false)
const graphNodes = ref<GraphNode[]>([])
const graphEdges = ref<GraphEdge[]>([])
const graphSvgSize = ref({ w: 720, h: 480 })

interface BenchmarkQuestion {
    id: string; query: string; answer: string; source_file_id?: string; difficulty?: string;
}
const showBenchmarkDialog = ref(false)
const benchmarkLoading = ref(false)
const benchmarkMaxQuestions = ref(20)
const benchmarkResult = ref<{
    kb_id: string; total_questions: number; questions: BenchmarkQuestion[];
} | null>(null)

interface SearchResult {
    chunk_id: string; content: string; kb_id?: string | null; file_id?: string | null;
    metadata?: Record<string, any>; dense_score?: number | null; sparse_score?: number | null;
    graph_score?: number | null; trgm_score?: number | null; rrf_score?: number | null;
    final_score?: number | null; source?: string;
}
const showSearchDialog = ref(false)
const searchLoading = ref(false)
const searchQuery = ref('')
const searchTopK = ref(10)
const searchStrategy = ref<'' | 'vector' | 'bm25' | 'hybrid' | 'hybrid_rerank' | 'graph' | 'hybrid_graph'>('hybrid')
const selectedKbIds = ref<string[]>([])
const searchResults = ref<SearchResult[]>([])

const showAclDialog = ref(false)
const acls = ref<Array<{ kb_id: string; grantee_uid: string; role: string; granted_at?: string }>>([])
const aclsLoading = ref(false)
const aclGrantForm = ref({ grantee_uid: '', role: 'read' })
const aclGranting = ref(false)
const aclRoleOptions = [
  { label: '只读 (read)', value: 'read' },
  { label: '读写 (write)', value: 'write' },
  { label: '管理员 (admin)', value: 'admin' },
]

let pollTimer: ReturnType<typeof setInterval> | null = null

const selectedKB = computed(() => kbs.value.find(k => k.id === selectedKbId.value) || null)

async function loadCanWrite() {
  if (!selectedKbId.value) { canWrite.value = false; return }
  try {
    canWrite.value = await knowledgeApi.checkKbAccess(selectedKbId.value, 'write')
  } catch {
    canWrite.value = true
  }
}

async function loadKBs() {
  loading.value = true
  try {
    kbs.value = await knowledgeApi.listKBs()
  } catch {
    ElMessage.error('加载知识库列表失败')
  } finally {
    loading.value = false
  }
}

const LS_SELECTED_KB = 'agentportcore:selectedKbId'

async function selectKB(kb: KnowledgeBase) {
  selectedKbId.value = kb.id
  selectedNodeId.value = null
  _treeLoadedOnce = false
  canWrite.value = false
  localStorage.setItem(LS_SELECTED_KB, kb.id)
  await Promise.all([loadTree(), loadTasks(), loadCanWrite()])
}

let _treeLoadedOnce = false
async function loadTree() {
  if (!selectedKbId.value) return
  treeLoading.value = true
  try {
    const newData = await knowledgeApi.getTree(selectedKbId.value)
    if (!_treeLoadedOnce) {
      expandedKeys.value = new Set(newData.filter(n => n.is_folder).map(n => n.id))
      _treeLoadedOnce = true
    } else {
      const keep = expandedKeys.value
      const rootFolders = newData.filter(n => n.is_folder && !n.parent_id).map(n => n.id)
      const merged = new Set(keep)
      for (const id of rootFolders) merged.add(id)
      expandedKeys.value = merged
    }
    treeData.value = newData
  } catch { treeData.value = [] }
  finally { treeLoading.value = false }
}

async function submitCreateFolder() {
  if (!selectedKbId.value || !createFolderName.value.trim()) return
  const trimmed = createFolderName.value.trim()
  const parentId = createFolderParentId.value
  if (flatRows.value.some(r => r.is_folder && r.parent_id === parentId && r.filename === trimmed)) {
    ElMessage.warning('该目录下已存在同名文件夹')
    return
  }
  try {
    const resp: any = await knowledgeApi.createFolder(selectedKbId.value, { name: trimmed, parent_id: parentId })
    ElMessage.success('文件夹已创建')
    showCreateFolderDialog.value = false
    createFolderName.value = ''
    createFolderParentId.value = null
    createFolderParentName.value = '根目录'
    const newId = resp?.id
    const idsToExpand: string[] = []
    if (parentId) {
      const parentAncestors = _findAncestors(parentId, treeData.value)
      if (parentAncestors) idsToExpand.push(...parentAncestors.map(a => a.id))
      idsToExpand.push(parentId)
    }
    if (newId) idsToExpand.push(newId)
    if (idsToExpand.length) {
      const s = new Set(expandedKeys.value)
      idsToExpand.forEach(id => s.add(id))
      expandedKeys.value = s
    }
    await loadTree()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '创建失败')
  }
}

function openCreateFolderDialog(parentId: string | null = null, parentName?: string) {
  createFolderParentId.value = parentId
  createFolderParentName.value = parentName || (parentId ? '未知' : '根目录')
  createFolderName.value = ''
  showCreateFolderDialog.value = true
}

function _countDescendants(folderId: string): { files: number; folders: number } {
  let files = 0, folders = 0
  const queue = [folderId]
  const seen = new Set<string>([folderId])
  while (queue.length) {
    const batch = queue.splice(0, queue.length)
    for (const row of flatRows.value) {
      if (row.parent_id && batch.includes(row.parent_id) && !seen.has(row.id)) {
        seen.add(row.id)
        if (row.is_folder) folders++
        else files++
        queue.push(row.id)
      }
    }
  }
  return { files, folders }
}

async function deleteFolder(f: KnowledgeFile) {
  if (!selectedKbId.value) return
  const { files, folders } = _countDescendants(f.id)
  const total = files + folders
  let detail = `将递归删除「${f.filename}」`
  if (total > 0) {
    const parts: string[] = []
    if (folders > 0) parts.push(`${folders} 个子文件夹`)
    if (files > 0) parts.push(`${files} 个文件`)
    detail += `，以及其下全部 ${parts.join('、')}`
  } else {
    detail += '（空文件夹）'
  }
  try {
    await ElMessageBox.confirm(
      detail + '。此操作不可恢复，是否确认删除？',
      '危险操作 · 递归删除文件夹',
      {
        type: 'error',
        confirmButtonText: '确认删除',
        cancelButtonText: '取消',
        confirmButtonClass: 'el-button--danger',
      }
    )
    await knowledgeApi.deleteFolder(selectedKbId.value, f.id)
    ElMessage.success(`文件夹已删除${total > 0 ? `（含 ${total} 个后代项目）` : ''}`)
    await loadTree()
    if (selectedNodeId.value === f.id) selectedNodeId.value = null
  } catch (e: any) { if (e !== 'cancel') ElMessage.error(e?.response?.data?.detail || e?.message || '删除失败') }
}

async function submitIngestQueue() {
  if (!selectedKbId.value || !ingestQueueForm.value.file_path.trim()) return
  ingestQueueSubmitting.value = true
  try {
    await knowledgeApi.ingestQueue(
      selectedKbId.value,
      ingestQueueForm.value.file_path.trim(),
      ingestQueueForm.value.chunking_strategy || undefined,
      selectedNodeId.value ?? undefined
    )
    ElMessage.success('已提交摄入队列')
    showIngestQueueDialog.value = false
    ingestQueueForm.value = { file_path: '', chunking_strategy: '' }
    await loadTasks()
  } catch (e: any) { ElMessage.error(e?.message || '提交失败') }
  finally { ingestQueueSubmitting.value = false }
}

async function submitGraphExtract() {
  if (!selectedKbId.value) return
  graphExtractSubmitting.value = true
  try {
    const resp = await knowledgeApi.graphExtract(
      graphExtractForm.value.source === 'file' ? graphExtractForm.value.file_path : undefined,
      graphExtractForm.value.source === 'text' ? graphExtractForm.value.text : undefined,
      selectedKbId.value
    )
    ElMessage.success(`实体: ${resp?.entities?.length ?? 0}，关系: ${resp?.relations?.length ?? 0}`)
    showGraphExtractDialog.value = false
    graphExtractForm.value = { source: 'text', text: '', file_path: '' }
  } catch (e: any) { ElMessage.error(e?.message || '抽取失败') }
  finally { graphExtractSubmitting.value = false }
}

let reindexPollingTimer: ReturnType<typeof setInterval> | null = null
async function openReindexProgress(taskId: string) {
  reindexPollingTaskId.value = taskId
  reindexPollingState.value = { status: 'running', progress: 0 }
  showReindexProgressDialog.value = true
  if (reindexPollingTimer) clearInterval(reindexPollingTimer)
  reindexPollingTimer = setInterval(async () => {
    if (!selectedKbId.value || !reindexPollingTaskId.value) return
    try {
      const state = await knowledgeApi.getReindexTask(selectedKbId.value, reindexPollingTaskId.value)
      reindexPollingState.value = {
        status: state?.status ?? 'running',
        progress: state?.progress ?? 0,
        updated_chunks: state?.updated_chunks ?? 0,
        updated_edges: state?.updated_edges ?? 0,
        new_embedding_model: state?.new_embedding_model,
        message: state?.message,
      }
      if (state?.status === 'completed' || state?.status === 'failed') {
        if (reindexPollingTimer) { clearInterval(reindexPollingTimer); reindexPollingTimer = null }
      }
    } catch { /* ignore polling errors */ }
  }, 1500)
}

async function loadStats() {
  statsLoading.value = true
  try {
    stats.value = await knowledgeApi.getStats() || {}
  } catch { stats.value = {} }
  finally { statsLoading.value = false }
}

async function submitCreateChunk() {
  if (!selectedKbId.value || !createChunkContent.value.trim()) {
    ElMessage.warning('内容不能为空')
    return
  }
  try {
    let meta: Record<string, any> | undefined
    if (createChunkMetadata.value.trim()) {
      try { meta = JSON.parse(createChunkMetadata.value) }
      catch { ElMessage.warning('metadata 不是合法 JSON，已忽略'); meta = undefined }
    }
    await knowledgeApi.createChunks(selectedKbId.value, [{
      content: createChunkContent.value.trim(),
      ...(meta ? { metadata: meta } : {}),
    }])
    ElMessage.success('已创建分块')
    showCreateChunkDialog.value = false
    createChunkContent.value = ''
    createChunkMetadata.value = ''
    if (chunksFileId.value) {
      chunks.value = await knowledgeApi.listFileChunks(selectedKbId.value, chunksFileId.value) || []
    }
    await loadStats()
  } catch (e: any) { ElMessage.error(e?.message || '创建失败') }
}

async function submitWebhook() {
  if (!webhookPayload.value.trim()) return
  webhookSubmitting.value = true
  webhookResult.value = null
  try {
    let payload: Record<string, any>
    try { payload = JSON.parse(webhookPayload.value) }
    catch { ElMessage.warning('payload 不是合法 JSON'); return }
    webhookResult.value = await knowledgeApi.webhook(payload)
    ElMessage.success('Webhook 已触发')
    await loadStats()
  } catch (e: any) { ElMessage.error(e?.response?.data?.detail || e?.message || '触发失败') }
  finally { webhookSubmitting.value = false }
}

async function loadTasks() {
  if (!selectedKbId.value) return
  tasksLoading.value = true
  try {
    tasks.value = await knowledgeApi.listIngestTasks(selectedKbId.value)
  } catch {
    tasks.value = []
  } finally {
    tasksLoading.value = false
  }
}

async function retryTask(row: KnowledgeIngestTask) {
  try {
    await ElMessageBox.confirm(`确认重试摄入任务 "${row.file_name || row.id}"？`, '重试确认', {
      type: 'warning', confirmButtonText: '重试', cancelButtonText: '取消',
    })
    await knowledgeApi.retryIngestTask(row.id)
    ElMessage.success('已提交重试')
    await loadTasks()
  } catch (e: any) {
    if (e !== 'cancel') ElMessage.error(e?.message || '重试失败')
  }
}

async function cancelTask(row: KnowledgeIngestTask) {
  try {
    await ElMessageBox.confirm(`确认取消摄入任务 "${row.file_name || row.id}"？`, '取消确认', {
      type: 'warning', confirmButtonText: '取消任务', cancelButtonText: '返回',
    })
    await knowledgeApi.cancelIngestTask(row.id)
    ElMessage.success('任务已取消')
    await loadTasks()
  } catch (e: any) {
    if (e !== 'cancel') ElMessage.error(e?.message || '取消失败')
  }
}

async function openAclDialog() {
  if (!selectedKbId.value) return
  showAclDialog.value = true
  await loadAcls()
}

async function loadAcls() {
  if (!selectedKbId.value) return
  aclsLoading.value = true
  try {
    acls.value = await knowledgeApi.listACLs(selectedKbId.value)
  } catch {
    acls.value = []
  } finally {
    aclsLoading.value = false
  }
}

async function grantAcl() {
  if (!selectedKbId.value) return
  const grantee = aclGrantForm.value.grantee_uid.trim()
  if (!grantee) { ElMessage.warning('请输入被授权用户 ID'); return }
  aclGranting.value = true
  try {
    await knowledgeApi.grantACL(selectedKbId.value, grantee, aclGrantForm.value.role)
    ElMessage.success('授权成功')
    aclGrantForm.value = { grantee_uid: '', role: 'read' }
    await loadAcls()
  } catch (e: any) {
    ElMessage.error(e?.message || '授权失败')
  } finally {
    aclGranting.value = false
  }
}

async function revokeAcl(granteeUid: string) {
  if (!selectedKbId.value) return
  try {
    await ElMessageBox.confirm(`确认撤销用户 ${granteeUid} 的授权？`, '撤销确认', {
      type: 'warning', confirmButtonText: '撤销', cancelButtonText: '取消',
    })
    await knowledgeApi.revokeACL(selectedKbId.value, granteeUid)
    ElMessage.success('已撤销授权')
    await loadAcls()
  } catch (e: any) {
    if (e !== 'cancel') ElMessage.error(e?.message || '撤销失败')
  }
}

function showChunkDetail(chunk: { id: string; content: string }) {
  ElMessageBox.alert(
    `<pre style="max-height:60vh;overflow:auto;white-space:pre-wrap;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:13px;line-height:1.6;margin:0;">${chunk.content.replace(/</g, '&lt;')}</pre>`,
    `Chunk ${chunk.id.slice(0, 8)}`,
    { dangerouslyUseHTMLString: true, customClass: 'chunk-detail-msgbox', confirmButtonText: '关闭' }
  )
}

function startEditChunk(chunk: { id: string; content: string }) {
  editingChunkId.value = chunk.id
  editingChunkContent.value = chunk.content
}

async function saveChunkEdit() {
  if (!editingChunkId.value || !selectedKbId.value) return
  try {
    await knowledgeApi.updateChunk(selectedKbId.value, editingChunkId.value, {
      content: editingChunkContent.value,
    })
    ElMessage.success('分块已更新')
    if (chunksFileId.value) {
      chunks.value = await knowledgeApi.listFileChunks(selectedKbId.value, chunksFileId.value) || []
    }
    editingChunkId.value = null
  } catch (e: any) {
    ElMessage.error(e?.message || '更新失败')
  }
}

function cancelChunkEdit() { editingChunkId.value = null }

async function deleteChunk(chunk: { id: string }) {
  if (!selectedKbId.value) return
  try {
    await ElMessageBox.confirm('确认删除该分块？删除后不可恢复', '删除确认', { type: 'warning' })
    await knowledgeApi.deleteChunk(selectedKbId.value, chunk.id)
    ElMessage.success('分块已删除')
    if (chunksFileId.value) {
      chunks.value = await knowledgeApi.listFileChunks(selectedKbId.value, chunksFileId.value) || []
    }
  } catch (e: any) {
    if (e !== 'cancel') ElMessage.error(e?.message || '删除失败')
  }
}

async function openChunkVersions(chunk: { id: string }) {
  if (!selectedKbId.value) return
  chunkVersionsForId.value = chunk.id
  showChunkVersionsDialog.value = true
  chunkVersionsLoading.value = true
  try {
    chunkVersions.value = await knowledgeApi.listChunkVersions(selectedKbId.value, chunk.id) || []
  } catch (e: any) {
    chunkVersions.value = []
    ElMessage.error(e?.message || '加载版本失败')
  } finally {
    chunkVersionsLoading.value = false
  }
}

async function restoreChunkVersion(version: { chunk_id: string; id: string; version: number }) {
  if (!selectedKbId.value) return
  try {
    await ElMessageBox.confirm(`确认恢复到版本 v${version.version}？当前版本将被覆盖`, '恢复确认', { type: 'warning' })
    await knowledgeApi.restoreChunkVersion(selectedKbId.value, version.chunk_id, version.id)
    ElMessage.success(`已恢复到 v${version.version}`)
    chunkVersions.value = await knowledgeApi.listChunkVersions(selectedKbId.value, version.chunk_id) || []
    if (chunksFileId.value) {
      chunks.value = await knowledgeApi.listFileChunks(selectedKbId.value, chunksFileId.value) || []
    }
  } catch (e: any) {
    if (e !== 'cancel') ElMessage.error(e?.message || '恢复失败')
  }
}

function openCreate() {
  createForm.value = {
    name: '',
    description: '',
    chunk_size: 512,
    chunk_overlap: 64,
    chunking_strategy: 'recursive',
    embedding_model: 'text-embedding-3-small',
    retrieval_strategy: 'hybrid_rerank',
    reranker_enabled: false,
    reranker_model: 'bge-reranker-v2-m3',
  }
  showCreateDialog.value = true
}

function openEdit(kb: KnowledgeBase) {
  editingKbId.value = kb.id
  editForm.value = {
    name: kb.name || '',
    description: kb.description || '',
    chunk_size: (kb as any).chunk_size ?? 512,
    chunk_overlap: (kb as any).chunk_overlap ?? 64,
    chunking_strategy: (kb as any).chunking_strategy || 'recursive',
    embedding_model: kb.embedding_model || 'text-embedding-3-small',
    retrieval_strategy: (kb as any).retrieval_strategy || 'hybrid_rerank',
    reranker_enabled: (kb as any).reranker_enabled ?? false,
    reranker_model: (kb as any).reranker_model || 'bge-reranker-v2-m3',
  }
  showEditDialog.value = true
}

function openChunks(file: KnowledgeFile) {
  if (!selectedKbId.value) return
  chunksFileId.value = file.id
  chunksDialogLoading.value = true
  showChunksDialog.value = true
  knowledgeApi.listFileChunks(selectedKbId.value, file.id)
    .then(data => { chunks.value = data || [] })
    .catch(() => { chunks.value = [] })
    .finally(() => { chunksDialogLoading.value = false })
}

async function openPreview(file: KnowledgeFile) {
  if (!selectedKbId.value) return
  showPreviewDialog.value = true
  previewLoading.value = true
  previewResult.value = null
  try {
    previewResult.value = await knowledgeApi.previewFile(selectedKbId.value, file.id)
  } catch (e: any) {
    ElMessage.error(e?.message || '预览加载失败')
    previewResult.value = {
      kb_id: selectedKbId.value,
      file_id: file.id,
      filename: file.filename,
      content_type: file.content_type || 'unknown',
      file_size: file.file_size ?? null,
      chunk_count: file.chunk_count ?? null,
      source_path: '',
      supported: false,
      preview_type: 'none',
      message: e?.message || '加载失败',
    }
  } finally {
    previewLoading.value = false
  }
}

function layoutCircular(nodes: GraphNode[], w: number, h: number) {
  const cx = w / 2, cy = h / 2
  const r = Math.min(w, h) * 0.38
  nodes.forEach((n, i) => {
    const a = (i / Math.max(nodes.length, 1)) * Math.PI * 2 - Math.PI / 2
    n.x = cx + r * Math.cos(a)
    n.y = cy + r * Math.sin(a)
  })
}

async function openGraphDialog() {
  if (!selectedKbId.value) return
  showGraphDialog.value = true
  graphLoading.value = true
  try {
    const resp = await knowledgeApi.getKBGraph(selectedKbId.value)
    const nodes: GraphNode[] = (resp?.nodes ?? []).map((n: any) => ({
      id: String(n.id), name: String(n.name ?? n.id).slice(0, 40), type: n.type,
    }))
    const edges: GraphEdge[] = (resp?.edges ?? []).map((e: any) => ({
      source: String(e.source), target: String(e.target), type: e.type,
    }))
    layoutCircular(nodes, graphSvgSize.value.w, graphSvgSize.value.h)
    graphNodes.value = nodes
    graphEdges.value = edges
  } catch (e: any) {
    ElMessage.error(e?.message || '图谱加载失败')
    graphNodes.value = []
    graphEdges.value = []
  } finally {
    graphLoading.value = false
  }
}

const graphNodeColor = (t?: string) => {
  const m: Record<string, string> = { entity: '#409EFF', concept: '#67C23A', chunk: '#E6A23C', relation: '#F56C6C' }
  return m[t || ''] || '#909399'
}

async function runBenchmark() {
  if (!selectedKbId.value) return
  showBenchmarkDialog.value = true
  benchmarkLoading.value = true
  benchmarkResult.value = null
  try {
    benchmarkResult.value = await knowledgeApi.generateBenchmark(selectedKbId.value, benchmarkMaxQuestions.value)
    if ((benchmarkResult.value?.total_questions ?? 0) === 0) {
      ElMessage.warning('该知识库无法生成 benchmark（可能需要更多已摄入文件）')
    } else {
      ElMessage.success(`已生成 ${benchmarkResult.value?.total_questions} 道评测题`)
    }
  } catch (e: any) {
    ElMessage.error(e?.message || 'Benchmark 生成失败')
  } finally {
    benchmarkLoading.value = false
  }
}

const difficultyTag = (d?: string) => {
  const m: Record<string, { text: string; type: string }> = {
    easy: { text: '简单', type: 'success' },
    medium: { text: '中等', type: 'warning' },
    hard: { text: '困难', type: 'danger' },
  }
  return m[d?.toLowerCase() || ''] || { text: d || '-', type: 'info' }
}

function openSearchDialog() {
  showSearchDialog.value = true
  searchResults.value = []
  searchQuery.value = ''
  selectedKbIds.value = selectedKbId.value ? [selectedKbId.value] : kbs.value.map(k => k.id)
}

async function runSearch() {
  if (!searchQuery.value.trim()) { ElMessage.warning('请输入查询词'); return }
  if (selectedKbIds.value.length === 0) { ElMessage.warning('请至少选择一个知识库'); return }
  searchLoading.value = true
  try {
    searchResults.value = await knowledgeApi.multiKBSearch(
      selectedKbIds.value,
      searchQuery.value.trim(),
      searchTopK.value,
      searchStrategy.value || undefined,
    )
    if (searchResults.value.length === 0) {
      ElMessage.info('未检索到相关内容')
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '检索失败')
    searchResults.value = []
  } finally {
    searchLoading.value = false
  }
}

function formatScore(s?: number | null) {
  if (s == null || isNaN(s)) return '-'
  return (s * 100).toFixed(1)
}

function kbNameById(id?: string | null) {
  if (!id) return '-'
  const kb = kbs.value.find(k => k.id === id)
  return kb ? kb.name : id.slice(0, 8)
}

async function submitEdit() {
  if (!editingKbId.value) return
  if (!editForm.value.name.trim()) {
    ElMessage.warning('请输入知识库名称')
    return
  }
  editSubmitting.value = true
  try {
    await knowledgeApi.updateKB(editingKbId.value, {
      name: editForm.value.name.trim(),
      description: editForm.value.description.trim() || undefined,
      chunk_size: editForm.value.chunk_size,
      chunk_overlap: editForm.value.chunk_overlap,
      chunking_strategy: editForm.value.chunking_strategy,
      embedding_model: editForm.value.embedding_model,
      retrieval_strategy: editForm.value.retrieval_strategy,
      reranker_enabled: editForm.value.reranker_enabled,
      reranker_model: editForm.value.reranker_model,
    } as any)
    ElMessage.success('知识库已更新')
    showEditDialog.value = false
    await loadKBs()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '更新失败')
  } finally {
    editSubmitting.value = false
  }
}

async function submitCreate() {
  if (!createForm.value.name.trim()) {
    ElMessage.warning('请输入知识库名称')
    return
  }
  createSubmitting.value = true
  try {
    await knowledgeApi.createKB({
      name: createForm.value.name.trim(),
      description: createForm.value.description.trim() || undefined,
      chunk_size: createForm.value.chunk_size,
      chunk_overlap: createForm.value.chunk_overlap,
      chunking_strategy: createForm.value.chunking_strategy,
      embedding_model: createForm.value.embedding_model,
      retrieval_strategy: createForm.value.retrieval_strategy,
      reranker_enabled: createForm.value.reranker_enabled,
      reranker_model: createForm.value.reranker_model,
    } as any)
    ElMessage.success('知识库创建成功')
    showCreateDialog.value = false
    await loadKBs()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '创建失败')
  } finally {
    createSubmitting.value = false
  }
}

async function handleExportKB(kb: KnowledgeBase, format: 'mindmap' | 'markdown') {
  try {
    let content: string
    let filename: string
    let mime: string
    if (format === 'mindmap') {
      const data = await knowledgeApi.exportMindmap(kb.id, 3)
      content = JSON.stringify(data, null, 2)
      filename = `${kb.name || kb.id}-mindmap.json`
      mime = 'application/json'
    } else {
      content = await knowledgeApi.exportMarkdown(kb.id)
      filename = `${kb.name || kb.id}.md`
      mime = 'text/markdown'
    }
    const blob = new Blob([content], { type: mime })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    a.click()
    URL.revokeObjectURL(url)
    ElMessage.success(`已导出 ${filename}`)
  } catch (e: any) {
    ElMessage.error(`导出失败: ${e?.message || ''}`)
  }
}

async function handleDeleteKB(kb: KnowledgeBase) {
  try {
    await ElMessageBox.confirm(
      `确认删除知识库「${kb.name}」？该操作将移除所有关联文件和向量分块。`,
      '删除确认',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await knowledgeApi.deleteKB(kb.id)
    ElMessage.success('知识库已删除')
    if (selectedKbId.value === kb.id) {
      selectedKbId.value = null
      treeData.value = []
      tasks.value = []
    }
    await loadKBs()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '删除失败')
  }
}

async function uploadToFolder(files: File[], folderId: string | null) {
  if (!selectedKbId.value || !files.length) return
  uploadingFolderId.value = folderId || '__root__'
  try {
    const resp: any = await knowledgeApi.uploadFilesBatch(selectedKbId.value, files, {
      parentId: folderId,
    })
    if (resp?.duplicate === files.length) {
      ElMessage.info(`所有 ${files.length} 个文件已存在，全部跳过`)
    } else {
      const parts: string[] = []
      if (resp?.success) parts.push(`${resp.success} 个已提交入库`)
      if (resp?.duplicate) parts.push(`${resp.duplicate} 个已跳过(重复)`)
      if (resp?.failed) {
        parts.push(`${resp.failed} 个失败`)
        for (const err of resp.errors || []) ElMessage.warning(`失败：${err.filename} - ${err.error}`)
      }
      ElMessage.success(parts.join('，') || `已处理 ${files.length} 个文件`)
    }
    await loadTasks()
    await loadTree()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '上传失败')
  } finally {
    uploadingFolderId.value = null
  }
}

function onRootFileInput(e: Event) {
  const input = e.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  uploadToFolder(files, null)
}
function onRowFileInput(e: Event, rowId: string) {
  const input = e.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  uploadToFolder(files, rowId)
}
function triggerRowUpload(rowId: string) {
  rowInputRefs.value[rowId]?.click()
}

function onRowDragOver(e: DragEvent, rowId: string) {
  e.preventDefault()
  e.stopPropagation()
  if (rowId && _findNode(rowId, treeData.value)?.is_folder) {
    dragOverRowId.value = rowId
  }
}
function onRowDragLeave(_e: DragEvent, rowId: string) {
  if (dragOverRowId.value === rowId) dragOverRowId.value = null
}
function onRowDrop(e: DragEvent, rowId: string) {
  e.preventDefault()
  e.stopPropagation()
  dragOverRowId.value = null
  if (!rowId) return
  const node = _findNode(rowId, treeData.value)
  if (!node?.is_folder) return
  const files = Array.from(e.dataTransfer?.files || []).filter(f => f.size > 0)
  if (!files.length) return
  uploadToFolder(files, rowId)
}
function onTableDragOver(e: DragEvent) {
  e.preventDefault()
}
function onTableDrop(e: DragEvent) {
  e.preventDefault()
  const files = Array.from(e.dataTransfer?.files || []).filter(f => f.size > 0)
  if (!files.length) return
  uploadToFolder(files, selectedNodeId.value)
}

async function handleDeleteFile(file: KnowledgeFile) {
  try {
    await ElMessageBox.confirm(`确认删除文件「${file.filename}」？`, '删除确认', { type: 'warning' })
  } catch {
    return
  }
  if (!selectedKbId.value) return
  try {
    await knowledgeApi.deleteFile(selectedKbId.value, file.id)
    ElMessage.success('文件已删除')
    await loadTree()
    await loadKBs()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '删除失败')
  }
}

function openImage(url: string | null | undefined) {
  if (url) window.open(url, '_blank')
}

function handleDownload(file: KnowledgeFile) {
  if (!selectedKbId.value) return
  const url = knowledgeApi.getFileDownloadUrl(selectedKbId.value, file.id)
  const a = document.createElement('a')
  a.href = url
  a.download = file.filename
  a.style.display = 'none'
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
}

async function handleReindex() {
  if (!selectedKbId.value) return
  try {
    await ElMessageBox.confirm('重索引将重新嵌入所有分块（可切换 embedding_model），运行期间知识库只读。是否继续？', '重索引确认', { type: 'warning' })
    const resp: any = await knowledgeApi.reindexKB(selectedKbId.value)
    const taskId: string | undefined = resp?.task_id || resp?.id
    if (taskId) {
      ElMessage.success(`重索引任务已提交 (${taskId.slice(0, 8)})`)
      openReindexProgress(taskId)
    } else {
      ElMessage.success('重索引任务已提交')
    }
    await loadTasks()
  } catch (e: any) {
    if (e !== 'cancel') ElMessage.error(e?.response?.data?.detail || e?.message || '重索引失败')
  }
}

function openUrlDialog() {
  urlForm.value = { url: '', urls: '', chunking_strategy: '' }
  showUrlDialog.value = true
}

async function submitUrlIngest() {
  if (!selectedKbId.value) return
  urlSubmitting.value = true
  try {
    const { url, urls: urlsText, chunking_strategy } = urlForm.value
    const chunks = chunking_strategy || undefined

    if (url.trim()) {
      await knowledgeApi.ingestUrl(selectedKbId.value, url.trim(), chunks)
      ElMessage.success('URL 摄入任务已提交')
    } else if (urlsText.trim()) {
      const urlList = urlsText.split('\n').map(u => u.trim()).filter(Boolean)
      if (urlList.length === 0) throw new Error('请至少输入一个 URL')
      await knowledgeApi.ingestUrlBatch(selectedKbId.value, urlList, chunks)
      ElMessage.success(`批量摄入任务已提交 (${urlList.length} 个 URL)`)
    } else {
      ElMessage.warning('请输入 URL')
      return
    }

    showUrlDialog.value = false
    await loadTasks()
    await loadTree()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || 'URL 摄入失败')
  } finally {
    urlSubmitting.value = false
  }
}

async function handleExportMindmap() {
  if (!selectedKbId.value) return
  try {
    const data = await knowledgeApi.exportMindmap(selectedKbId.value)
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `${selectedKB.value?.name || 'kb'}_mindmap.json`
    a.click()
    URL.revokeObjectURL(a.href)
    ElMessage.success('MindMap 已导出')
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '导出失败')
  }
}

async function handleExportMarkdown() {
  if (!selectedKbId.value) return
  try {
    const md = await knowledgeApi.exportMarkdown(selectedKbId.value)
    const blob = new Blob([md], { type: 'text/markdown' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `${selectedKB.value?.name || 'kb'}_export.md`
    a.click()
    URL.revokeObjectURL(a.href)
    ElMessage.success('Markdown 已导出')
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '导出失败')
  }
}

async function handleGenerateBenchmark() {
  if (!selectedKbId.value) return
  try {
    await ElMessageBox.confirm('将从当前知识库的 chunk 自动生成评估 QA 集，用于检索策略对比评估。是否继续？', '生成 Benchmark', { type: 'info' })
  } catch {
    return
  }
  try {
    const data = await knowledgeApi.generateBenchmark(selectedKbId.value, 30)
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `${selectedKB.value?.name || 'kb'}_benchmark.json`
    a.click()
    URL.revokeObjectURL(a.href)
    ElMessage.success(`Benchmark 已生成 (${data.total_questions} 题)`)
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '生成失败')
  }
}

function startPolling() {
  pollTimer = setInterval(() => {
    if (selectedKbId.value) {
      loadTasks()
    }
  }, 3000)
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

function statusTag(status: string) {
  const map: Record<string, { type: string; text: string }> = {
    pending: { type: 'info', text: '等待中' },
    running: { type: 'warning', text: '运行中' },
    parsing: { type: 'warning', text: '解析中' },
    indexing: { type: 'warning', text: '索引中' },
    indexed: { type: 'success', text: '已索引' },
    completed: { type: 'success', text: '完成' },
    failed: { type: 'danger', text: '失败' },
    error: { type: 'danger', text: '错误' },
    deleted: { type: 'info', text: '已删除' },
  }
  return map[status] || { type: 'info', text: status }
}

function formatSize(bytes: number | null | undefined) {
  if (!bytes) return '-'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`
}

const IMAGE_EXTS = new Set(['png', 'jpg', 'jpeg', 'webp', 'gif', 'bmp', 'tiff', 'tif', 'heic'])
const AUDIO_EXTS = new Set(['mp3', 'wav', 'ogg', 'flac', 'm4a', 'aac', 'opus', 'webm'])
const VIDEO_EXTS = new Set(['mp4', 'mov', 'avi', 'mkv', 'm4v'])

function fileIconByExt(name: string): { icon: string; color: string } {
  const ext = (name?.split('.').pop() || '').toLowerCase()
  if (IMAGE_EXTS.has(ext)) return { icon: '🖼', color: '#f59e0b' }
  if (AUDIO_EXTS.has(ext)) return { icon: '🎵', color: '#10b981' }
  if (VIDEO_EXTS.has(ext)) return { icon: '🎬', color: '#8b5cf6' }
  return { icon: '📄', color: '#409eff' }
}

onMounted(async () => {
  await Promise.all([loadKBs(), loadStats()])
  const savedKbId = localStorage.getItem(LS_SELECTED_KB)
  const targetKb = savedKbId
    ? kbs.value.find((k: KnowledgeBase) => k.id === savedKbId)
    : null
  if (targetKb) {
    await selectKB(targetKb)
  } else if (kbs.value.length > 0) {
    await selectKB(kbs.value[0])
  }
  startPolling()
})

onUnmounted(() => stopPolling())
</script>

<template>
<div class="kb-page">
  <el-row :gutter="12" class="stats-row">
    <el-col :span="8">
      <el-card v-loading="statsLoading" shadow="hover" class="stat-card">
        <el-statistic title="知识库总数" :value="stats.kb_count ?? 0">
          <template #prefix><el-icon style="color:#409eff"><Collection /></el-icon></template>
        </el-statistic>
      </el-card>
    </el-col>
    <el-col :span="8">
      <el-card v-loading="statsLoading" shadow="hover" class="stat-card">
        <el-statistic title="文件总数" :value="stats.total_files ?? 0">
          <template #prefix><el-icon style="color:#67c23a"><Document /></el-icon></template>
        </el-statistic>
      </el-card>
    </el-col>
    <el-col :span="8">
      <el-card v-loading="statsLoading" shadow="hover" class="stat-card">
        <el-statistic title="分块总数" :value="stats.total_chunks ?? 0">
          <template #prefix><el-icon style="color:#e6a23c"><Grid /></el-icon></template>
        </el-statistic>
      </el-card>
    </el-col>
  </el-row>

  <el-row :gutter="16" class="main-row">
    <el-col :span="8" class="kb-list-col">
        <el-card class="kb-list-card">
          <template #header>
            <div class="toolbar">
              <span>知识库列表</span>
              <div class="actions">
                <el-button size="small" @click="loadKBs" :loading="loading">刷新</el-button>
                <el-button type="primary" size="small" @click="openCreate">新建</el-button>
              </div>
            </div>
          </template>

          <div v-loading="loading" class="kb-list">
            <div
              v-for="kb in kbs"
              :key="kb.id"
              class="kb-item"
              :class="{ active: selectedKbId === kb.id }"
              @click="selectKB(kb)"
            >
              <div class="kb-name">{{ kb.name }}</div>
              <div class="kb-meta">
                <el-tag size="small" effect="plain">{{ kb.embedding_model }}</el-tag>
                <span class="kb-stats">
                  <span>{{ kb.file_count }} 文件</span>
                  <span>{{ kb.chunk_count }} 分块</span>
                </span>
              </div>
              <div class="kb-desc" v-if="kb.description">{{ kb.description }}</div>
              <el-button
                v-if="kb.capabilities?.includes('write')"
                class="kb-acl"
                size="small"
                link
                type="primary"
                @click.stop="selectKB(kb); openAclDialog()"
              >权限</el-button>
              <el-dropdown trigger="click" @command="(c: any) => handleExportKB(kb, c as 'mindmap' | 'markdown')">
                <el-button class="kb-export" size="small" link type="success">导出</el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="markdown">Markdown</el-dropdown-item>
                    <el-dropdown-item command="mindmap">思维导图 JSON</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
              <el-button
                class="kb-delete"
                size="small"
                link
                type="danger"
                @click.stop="handleDeleteKB(kb)"
              >删除</el-button>
            </div>
            <el-empty v-if="!loading && kbs.length === 0" description="暂无知识库，点击右上角「新建」创建" />
          </div>
        </el-card>
      </el-col>

      <el-col :span="16" class="kb-detail-col">
        <template v-if="selectedKB">
          <el-card class="kb-detail-card">
            <template #header>
              <div class="toolbar kb-detail-toolbar">
                <div class="kb-detail-title">「{{ selectedKB.name }}」文件管理</div>
                <div class="actions">
      <el-button size="small" @click="loadTree" :loading="treeLoading">刷新</el-button>
      <el-button v-if="canWrite" size="small" @click="openEdit(selectedKB!)">编辑</el-button>
      <el-button v-if="canWrite" size="small" type="warning" @click="handleReindex">重索引</el-button>
      <el-button size="small" type="success" plain @click="openGraphDialog" :loading="graphLoading">知识图谱</el-button>
      <el-button size="small" type="primary" @click="runBenchmark" :loading="benchmarkLoading">Benchmark</el-button>
      <el-button size="small" @click="openSearchDialog">检索测试</el-button>
      <el-button v-if="canWrite" size="small" type="primary" plain @click="openUrlDialog">URL摄入</el-button>
                  <el-dropdown trigger="click">
                    <el-button size="small" type="info" plain>导出</el-button>
                    <template #dropdown>
                      <el-dropdown-menu>
                        <el-dropdown-item @click="handleExportMarkdown">Markdown (.md)</el-dropdown-item>
                        <el-dropdown-item @click="handleExportMindmap">MindMap (.json)</el-dropdown-item>
                      </el-dropdown-menu>
                    </template>
                  </el-dropdown>
      <el-button v-if="canWrite" size="small" type="success" plain @click="handleGenerateBenchmark">Benchmark</el-button>
      <el-button v-if="canWrite" size="small" type="info" plain @click="showIngestQueueDialog = true">本地摄入队列</el-button>
      <el-button size="small" type="primary" plain @click="showGraphExtractDialog = true">抽取图谱</el-button>
  <el-button size="small" @click="showReindexProgressDialog = true">重索引进度</el-button>
  <el-button v-if="canWrite" size="small" type="warning" plain @click="showWebhookDialog = true">Webhook 测试</el-button>
</div>
              </div>
            </template>

<input ref="rootInputRef" type="file" :accept="ACCEPTED_MIME" multiple style="display:none" @change="onRootFileInput" />

<div
  class="kb-folder-bar"
  :class="{ 'kb-drop-active': canWrite }"
  @dragover="onTableDragOver"
  @drop="onTableDrop"
  style="margin-bottom: 12px"
>
  <div style="display:flex; align-items:center; gap:8px; overflow-x:auto; white-space:nowrap; padding-bottom:4px">
    <span style="color:#606266; font-size:13px; flex-shrink:0">位置：</span>
    <el-breadcrumb separator="/" style="flex-shrink:0">
      <el-breadcrumb-item :to="{ path: '' }" @click.prevent="enterFolder(null as any)">
        <a style="cursor:pointer" :style="{ color: !selectedNodeId ? '#409eff' : '' }">📂 根目录</a>
      </el-breadcrumb-item>
      <el-breadcrumb-item v-for="node in currentBreadcrumb" :key="node.id">
        <a style="cursor:pointer" :style="{ color: selectedNodeId === node.id ? '#409eff' : '' }" @click.prevent="enterFolder(node)">{{ node.filename }}</a>
      </el-breadcrumb-item>
    </el-breadcrumb>
  </div>
  <div style="display:flex; align-items:center; gap:8px; margin-top:8px">
    <el-button size="small" plain @click="loadTree" :loading="treeLoading" title="刷新文件结构">
      <el-icon style="margin-right:4px"><Refresh /></el-icon>刷新
    </el-button>
    <span style="flex:1" />
    <el-button v-if="canWrite" size="small" type="primary" @click="rootInputRef?.click()" :loading="uploadingFolderId === '__root__'">
      <el-icon style="margin-right:4px"><UploadFilled /></el-icon>上传文件到{{ selectedNodeId ? '当前目录' : '根目录' }}
    </el-button>
    <el-button v-if="canWrite" size="small" type="primary" plain @click="openCreateFolderDialog(selectedNodeId, currentBreadcrumb[currentBreadcrumb.length-1]?.filename)">+ 新建文件夹</el-button>
  </div>
</div>

<el-table
  :data="visibleRows"
  v-loading="treeLoading"
  row-key="id"
  :row-class-name="({ row }: any) => {
    const cls: string[] = []
    if (row.is_folder && row.id === selectedNodeId) cls.push('row-selected-folder')
    if (row.is_folder && row.id === dragOverRowId) cls.push('row-drop-target')
    return cls.join(' ')
  }"
  stripe
  size="default"
  highlight-current-row
  @row-click="(row: KnowledgeFile) => { if (row.is_folder) selectedNodeId = row.id }"
  @row-dblclick="(row: KnowledgeFile) => { if (row.is_folder) enterFolder(row) }"
  :empty-text="'暂无文件，请先上传或新建文件夹'"
>
  <el-table-column label="名称" min-width="280" show-overflow-tooltip>
  <template #default="{ row }">
    <div
      class="kb-name-cell"
      :style="{ paddingLeft: (row._level * 24) + 'px' }"
      @dragover.stop="onRowDragOver($event, row.id)"
      @dragleave.stop="onRowDragLeave($event, row.id)"
      @drop.stop="onRowDrop($event, row.id)"
    >
      <el-icon
        v-if="row.is_folder && row._hasChildren"
        class="kb-expand-icon"
        @click.stop="toggleExpand(row.id)"
        :style="{ cursor: 'pointer' }"
      >
        <ArrowDown v-if="expandedKeys.has(row.id)" />
        <ArrowRight v-else />
      </el-icon>
      <span v-else class="kb-expand-placeholder" />
      <el-icon v-if="row.is_folder" style="color:#e6a23c;margin-right:2px"><Folder v-if="!expandedKeys.has(row.id)" /><FolderOpened v-else /></el-icon>
      <template v-else>
        <img
          v-if="row.thumbnail_url"
          :src="row.thumbnail_url"
          class="file-thumb"
          @click="row.content_type === 'image' ? openImage(row.thumbnail_url) : null"
        />
        <span v-else style="margin-right:2px;font-size:14px" :style="{ color: fileIconByExt(row.filename).color }">{{ fileIconByExt(row.filename).icon }}</span>
      </template>
      <span :style="{ fontWeight: row.is_folder ? 600 : 400 }">{{ row.filename }}</span>
    </div>
  </template>
</el-table-column>
  <el-table-column label="类型" width="110">
    <template #default="{ row }">
      <el-tag v-if="row.is_folder" size="small" type="warning" effect="plain">文件夹</el-tag>
      <el-tag v-else size="small" effect="plain">{{ row.content_type }}</el-tag>
    </template>
  </el-table-column>
  <el-table-column label="状态" width="100">
    <template #default="{ row }">
      <el-tag v-if="!row.is_folder" :type="statusTag(row.status).type as any" size="small">{{ statusTag(row.status).text }}</el-tag>
      <span v-else style="color:#909399;font-size:12px">—</span>
    </template>
  </el-table-column>
  <el-table-column label="大小" width="110" align="right">
    <template #default="{ row }">{{ row.is_folder ? '—' : formatSize(row.file_size) }}</template>
  </el-table-column>
  <el-table-column prop="chunk_count" label="分块" width="75" align="right" />
  <el-table-column prop="token_count" label="Token" width="90" align="right" />
  <el-table-column prop="version" label="版本" width="65" align="center" />
  <el-table-column label="操作" width="340" fixed="right">
    <template #default="{ row }">
      <template v-if="row.is_folder">
        <el-button v-if="canWrite" size="small" link type="primary" @click="openCreateFolderDialog(row.id, row.filename)">+ 子目录</el-button>
        <el-button v-if="canWrite" size="small" link type="success" @click="triggerRowUpload(row.id)" :loading="uploadingFolderId === row.id">
          <el-icon style="vertical-align:-3px;margin-right:2px"><UploadFilled /></el-icon>上传
        </el-button>
        <input
          :ref="(el: any) => { if (el) rowInputRefs[row.id] = el }"
          type="file"
          :accept="ACCEPTED_MIME"
          multiple
          style="display:none"
          @change="(e: any) => onRowFileInput(e, row.id)"
        />
        <el-button size="small" link type="primary" @click="enterFolder(row)">进入</el-button>
        <el-button v-if="canWrite" size="small" link type="danger" @click="deleteFolder(row)">删除</el-button>
      </template>
      <template v-else>
        <el-button size="small" link type="success" @click="openPreview(row)">预览</el-button>
        <el-button size="small" link type="primary" @click="handleDownload(row)">下载</el-button>
        <el-button size="small" link type="info" @click="openChunks(row)">分块</el-button>
        <el-button v-if="canWrite" size="small" link type="danger" @click="handleDeleteFile(row)">删除</el-button>
      </template>
    </template>
  </el-table-column>
</el-table>
          </el-card>

          <el-card class="tasks-card" style="margin-top: 16px">
            <template #header>
              <div class="toolbar">
                <span>摄入任务（实时轮询）</span>
                <el-tag size="small" type="info" effect="plain">3s 轮询</el-tag>
              </div>
            </template>
            <el-table :data="tasks" v-loading="tasksLoading" stripe size="default">
              <el-table-column label="文件名" min-width="180" show-overflow-tooltip>
                <template #default="{ row }">
                  <span style="margin-right:6px;font-size:14px" :style="{ color: fileIconByExt(row.file_name).color }">{{ fileIconByExt(row.file_name).icon }}</span>
                  <span>{{ row.file_name }}</span>
                </template>
              </el-table-column>
              <el-table-column label="状态" width="110">
                <template #default="{ row }">
                  <el-tag :type="statusTag(row.status).type as any" size="small">
                    {{ statusTag(row.status).text }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="进度" width="180">
                <template #default="{ row }">
                  <el-progress
                    :percentage="row.progress_percent"
                    :status="row.status === 'failed' ? 'exception' : row.status === 'completed' ? 'success' : undefined"
                    :stroke-width="10"
                  />
                </template>
              </el-table-column>
              <el-table-column prop="chunks_written" label="分块" width="80" align="right" />
              <el-table-column prop="retry_count" label="重试" width="80" align="center" />
              <el-table-column prop="error_message" label="错误" min-width="200" show-overflow-tooltip />
              <el-table-column label="操作" width="160" fixed="right">
                <template #default="{ row }">
                  <el-button
                    link
                    size="small"
                    type="primary"
                    :disabled="!['failed', 'cancelled'].includes(row.status)"
                    @click="retryTask(row)"
                  >重试</el-button>
                  <el-button
                    link
                    size="small"
                    type="danger"
                    :disabled="!['pending', 'running'].includes(row.status)"
                    @click="cancelTask(row)"
                  >取消</el-button>
                </template>
              </el-table-column>
            </el-table>
            <el-empty v-if="!tasksLoading && tasks.length === 0" description="暂无摄入任务" />
          </el-card>
        </template>

        <el-card v-else class="kb-empty-card">
          <el-empty description="请在左侧选择或创建一个知识库" />
        </el-card>
      </el-col>
    </el-row>

    <el-dialog v-model="showCreateDialog" title="新建知识库" width="640px" :close-on-click-modal="false">
      <el-form :model="createForm" label-width="120px" label-position="right">
        <el-divider content-position="left">基础信息</el-divider>
        <el-form-item label="名称" required>
          <el-input v-model="createForm.name" placeholder="例如：产品文档库" maxlength="64" show-word-limit />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="createForm.description" type="textarea" rows="2" placeholder="可选，简要描述知识库用途" />
        </el-form-item>

        <el-divider content-position="left">分块策略</el-divider>
        <el-form-item label="分块策略">
          <el-select v-model="createForm.chunking_strategy" style="width: 100%">
            <el-option v-for="opt in chunkingStrategyOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
        </el-form-item>
        <el-row :gutter="16">
          <el-col :span="12">
            <el-form-item label="chunk_size">
              <el-input-number v-model="createForm.chunk_size" :min="64" :max="4096" :step="32" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="chunk_overlap">
              <el-input-number v-model="createForm.chunk_overlap" :min="0" :max="1024" :step="8" style="width: 100%" />
            </el-form-item>
          </el-col>
        </el-row>

        <el-divider content-position="left">Embedding 模型</el-divider>
        <el-form-item label="Embedding 模型">
          <el-select v-model="createForm.embedding_model" style="width: 100%">
            <el-option v-for="opt in embeddingModelOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
        </el-form-item>

        <el-divider content-position="left">检索策略</el-divider>
        <el-form-item label="检索策略">
          <el-select v-model="createForm.retrieval_strategy" style="width: 100%">
            <el-option v-for="opt in retrievalStrategyOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
        </el-form-item>
        <el-form-item label="启用 Reranker">
          <el-switch v-model="createForm.reranker_enabled" />
          <span class="hint-text">重排序器可提升混合检索精度，需本地加载 bge-reranker-v2-m3</span>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showCreateDialog = false">取消</el-button>
        <el-button type="primary" @click="submitCreate" :loading="createSubmitting">创建</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showEditDialog" title="编辑知识库" width="640px" :close-on-click-modal="false">
      <el-form :model="editForm" label-width="120px" label-position="right">
        <el-divider content-position="left">基础信息</el-divider>
        <el-form-item label="名称" required>
          <el-input v-model="editForm.name" placeholder="知识库名称" maxlength="64" show-word-limit />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="editForm.description" type="textarea" rows="2" placeholder="可选" />
        </el-form-item>

        <el-divider content-position="left">分块策略</el-divider>
        <el-form-item label="分块策略">
          <el-select v-model="editForm.chunking_strategy" style="width: 100%">
            <el-option v-for="opt in chunkingStrategyOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
        </el-form-item>
        <el-row :gutter="16">
          <el-col :span="12">
            <el-form-item label="chunk_size">
              <el-input-number v-model="editForm.chunk_size" :min="64" :max="4096" :step="32" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="chunk_overlap">
              <el-input-number v-model="editForm.chunk_overlap" :min="0" :max="1024" :step="8" style="width: 100%" />
            </el-form-item>
          </el-col>
        </el-row>

        <el-divider content-position="left">Embedding 模型</el-divider>
        <el-form-item label="Embedding 模型">
          <el-select v-model="editForm.embedding_model" style="width: 100%">
            <el-option v-for="opt in embeddingModelOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
        </el-form-item>

        <el-divider content-position="left">检索策略</el-divider>
        <el-form-item label="检索策略">
          <el-select v-model="editForm.retrieval_strategy" style="width: 100%">
            <el-option v-for="opt in retrievalStrategyOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
        </el-form-item>
        <el-form-item label="启用 Reranker">
          <el-switch v-model="editForm.reranker_enabled" />
          <span class="hint-text">重排序器可提升混合检索精度，需本地加载 bge-reranker-v2-m3</span>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showEditDialog = false">取消</el-button>
        <el-button type="primary" @click="submitEdit" :loading="editSubmitting">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showChunksDialog" title="文件分块" width="860px" top="5vh" :close-on-click-modal="true">
  <el-alert
    v-if="chunksFileId"
    type="info"
    :closable="false"
    show-icon
    :title="`共 ${chunks.length} 个分块`"
    style="margin-bottom: 12px"
  />
  <el-table :data="chunks" v-loading="chunksDialogLoading" stripe size="small" max-height="520">
    <el-table-column label="#" width="60" align="center">
      <template #default="{ $index }">{{ $index + 1 }}</template>
    </el-table-column>
    <el-table-column prop="chunk_index" label="idx" width="80" align="center" />
    <el-table-column label="内容" min-width="400" show-overflow-tooltip>
      <template #default="{ row }">
        <template v-if="editingChunkId === row.id">
          <el-input
            v-model="editingChunkContent"
            type="textarea"
            :rows="4"
            size="small"
            resize="vertical"
          />
          <div style="margin-top:6px">
            <el-button type="primary" size="small" @click="saveChunkEdit">保存</el-button>
            <el-button size="small" @click="cancelChunkEdit">取消</el-button>
          </div>
        </template>
        <template v-else>{{ row.content }}</template>
      </template>
    </el-table-column>
    <el-table-column prop="version" label="v" width="60" align="center" />
    <el-table-column label="token" width="80" align="right">
      <template #default="{ row }">{{ row.metadata?.token_count ?? '-' }}</template>
    </el-table-column>
    <el-table-column label="操作" width="160" fixed="right">
      <template #default="{ row }">
        <el-button size="small" link type="primary" @click="showChunkDetail(row)">详情</el-button>
        <el-button size="small" link type="warning" @click="startEditChunk(row)">编辑</el-button>
        <el-button size="small" link type="info" @click="openChunkVersions(row)">版本</el-button>
        <el-button size="small" link type="danger" @click="deleteChunk(row)">删除</el-button>
      </template>
    </el-table-column>
  </el-table>
  <el-empty v-if="!chunksDialogLoading && chunks.length === 0" description="该文件暂无分块" />
  <template #footer>
    <el-button v-if="canWrite" type="primary" @click="showCreateChunkDialog = true">+ 手动新建分块</el-button>
    <el-button @click="showChunksDialog = false">关闭</el-button>
  </template>
</el-dialog>

<el-dialog v-model="showCreateChunkDialog" title="手动新建分块" width="560px" :close-on-click-modal="false">
  <el-form label-width="90px">
    <el-form-item label="内容" required>
      <el-input v-model="createChunkContent" type="textarea" :rows="8" placeholder="直接粘贴或键入分块内容..." />
    </el-form-item>
    <el-form-item label="metadata (JSON)">
      <el-input
        v-model="createChunkMetadata"
        type="textarea"
        :rows="3"
        placeholder='{ "source": "manual", "page": 1 } — 可选'
      />
    </el-form-item>
  </el-form>
  <template #footer>
    <el-button @click="showCreateChunkDialog = false">取消</el-button>
    <el-button type="primary" @click="submitCreateChunk">创建并嵌入</el-button>
  </template>
</el-dialog>

<el-dialog
  v-model="showChunkVersionsDialog"
  title="分块版本历史"
  width="680px"
  :close-on-click-modal="true"
>
  <el-alert
    v-if="chunkVersionsForId"
    type="info"
    :closable="false"
    show-icon
    :title="`Chunk ${chunkVersionsForId.slice(0, 8)} — 共 ${chunkVersions.length} 个版本`"
    style="margin-bottom: 12px"
  />
  <el-timeline v-loading="chunkVersionsLoading">
    <el-timeline-item
      v-for="v in chunkVersions"
      :key="v.id"
      :timestamp="v.created_at ? new Date(v.created_at).toLocaleString() : ''"
      :type="v.version === chunkVersions.length ? 'primary' : 'info'"
      placement="top"
    >
      <div class="cv-version-row">
        <strong>v{{ v.version }}</strong>
        <el-button
          size="small"
          link
          type="primary"
          @click="restoreChunkVersion(v)"
          :disabled="v.version === Math.max(...chunkVersions.map(cv => cv.version))"
        >恢复此版本</el-button>
      </div>
      <div class="cv-content-preview">{{ v.content && v.content.length > 200 ? v.content.slice(0, 200) + '…' : v.content }}</div>
    </el-timeline-item>
  </el-timeline>
  <el-empty v-if="!chunkVersionsLoading && chunkVersions.length === 0" description="暂无版本历史" />
</el-dialog>

<el-dialog v-model="showCreateFolderDialog" :title="createFolderParentId ? `在「${createFolderParentName}」下新建文件夹` : '新建文件夹'" width="400px" :close-on-click-modal="false">
  <el-form label-width="80px">
    <el-form-item label="文件夹名">
      <el-input v-model="createFolderName" placeholder="例如：产品文档" maxlength="100" clearable />
    </el-form-item>
    <el-form-item label="父目录">
      <el-tag v-if="!createFolderParentId" type="info" effect="plain">根目录</el-tag>
      <el-tag v-else type="warning" effect="plain">📂 {{ createFolderParentName }}</el-tag>
    </el-form-item>
  </el-form>
  <template #footer>
    <el-button @click="showCreateFolderDialog = false">取消</el-button>
    <el-button type="primary" @click="submitCreateFolder">创建</el-button>
  </template>
</el-dialog>

<el-dialog
  v-model="showWebhookDialog"
  title="Webhook 推送测试"
  width="580px"
  :close-on-click-modal="false"
>
  <el-alert type="info" :closable="false" show-icon style="margin-bottom:12px">
    向后端 <code>/v1/knowledge/sources/webhook</code> 端点推送任意 JSON payload，用于模拟外部系统触发摄入。
  </el-alert>
  <el-input
    v-model="webhookPayload"
    type="textarea"
    :rows="10"
    placeholder='{ "kb_id": "...", "event": "file_uploaded", "file_path": "/path/to/file.pdf" }'
  />
  <div v-if="webhookResult" style="margin-top:12px">
    <div style="color:#606266; font-size:13px">响应：</div>
    <pre class="webhook-response">{{ JSON.stringify(webhookResult, null, 2) }}</pre>
  </div>
  <template #footer>
    <el-button @click="showWebhookDialog = false">取消</el-button>
    <el-button type="primary" :loading="webhookSubmitting" @click="submitWebhook">发送</el-button>
  </template>
</el-dialog>

<el-dialog
  v-model="showIngestQueueDialog"
  title="触发本地文件摄入队列"
  width="480px"
  :close-on-click-modal="false"
>
  <el-form :model="ingestQueueForm" label-width="90px">
    <el-form-item label="文件路径" required>
      <el-input v-model="ingestQueueForm.file_path" placeholder="/path/to/local/file.pdf" />
      <div style="color:#909399; font-size:12px; margin-top:4px">
        此路径需在后端服务所在机器上可访问（服务器本地路径）
      </div>
    </el-form-item>
    <el-form-item label="分块策略">
      <el-select v-model="ingestQueueForm.chunking_strategy" placeholder="默认" clearable style="width:100%">
        <el-option label="递归分块" value="recursive" />
        <el-option label="语义分块" value="semantic" />
        <el-option label="分隔符分块" value="separator" />
      </el-select>
    </el-form-item>
  </el-form>
  <template #footer>
    <el-button @click="showIngestQueueDialog = false">取消</el-button>
    <el-button type="primary" :loading="ingestQueueSubmitting" @click="submitIngestQueue">提交队列</el-button>
  </template>
</el-dialog>

<el-dialog
  v-model="showGraphExtractDialog"
  title="主动抽取实体关系"
  width="520px"
  :close-on-click-modal="false"
>
  <el-form :model="graphExtractForm" label-width="110px">
    <el-form-item label="来源">
      <el-radio-group v-model="graphExtractForm.source">
        <el-radio value="text">直接文本</el-radio>
        <el-radio value="file">服务器文件</el-radio>
      </el-radio-group>
    </el-form-item>
    <el-form-item v-if="graphExtractForm.source === 'text'" label="文本内容">
      <el-input v-model="graphExtractForm.text" type="textarea" :rows="6" placeholder="粘贴要抽取的文本..." />
    </el-form-item>
    <el-form-item v-else label="文件路径">
      <el-input v-model="graphExtractForm.file_path" placeholder="/path/to/file.txt" />
    </el-form-item>
  </el-form>
  <template #footer>
    <el-button @click="showGraphExtractDialog = false">取消</el-button>
    <el-button type="primary" :loading="graphExtractSubmitting" @click="submitGraphExtract">开始抽取</el-button>
  </template>
</el-dialog>

<el-dialog
  v-model="showReindexProgressDialog"
  title="重索引进度"
  width="520px"
  :close-on-click-modal="true"
>
  <div v-if="reindexPollingTaskId" style="margin-bottom:12px">
    <div style="display:flex; justify-content:space-between; margin-bottom:6px">
      <span>任务 ID: {{ reindexPollingTaskId.slice(0, 12) }}</span>
      <el-tag v-if="reindexPollingState.status === 'completed'" type="success" size="small">已完成</el-tag>
      <el-tag v-else-if="reindexPollingState.status === 'failed'" type="danger" size="small">失败</el-tag>
      <el-tag v-else type="warning" size="small">运行中</el-tag>
    </div>
    <el-progress
      :percentage="reindexPollingState.progress ?? 0"
      :color="reindexPollingState.status === 'failed' ? '#f56c6c' : '#409eff'"
      :status="reindexPollingState.status === 'completed' ? 'success' : (reindexPollingState.status === 'failed' ? 'exception' : '')"
    />
    <div style="color:#606266; font-size:13px; margin-top:6px">
      模型：{{ reindexPollingState.new_embedding_model || '-' }}
      ｜ 更新分块：{{ reindexPollingState.updated_chunks ?? 0 }}
      ｜ 更新边：{{ reindexPollingState.updated_edges ?? 0 }}
    </div>
  </div>
  <div v-else style="color:#909399">请先触发重索引</div>
</el-dialog>

    <el-dialog v-model="showUrlDialog" title="URL 摄入" width="520px" :close-on-click-modal="false">
      <el-form :model="urlForm" label-width="80px">
        <el-form-item label="单个URL">
          <el-input v-model="urlForm.url" placeholder="https://example.com/page" clearable maxlength="2048" />
        </el-form-item>
        <el-form-item label="批量URL">
          <el-input
            v-model="urlForm.urls"
            type="textarea"
            :rows="4"
            placeholder="每行一个 URL，最多 50 个&#10;https://example.com/a&#10;https://example.com/b"
          />
        </el-form-item>
        <el-form-item label="分块策略">
          <el-select v-model="urlForm.chunking_strategy" placeholder="默认（递归分块）" clearable style="width: 100%">
            <el-option label="递归分块" value="recursive" />
            <el-option label="语义分块" value="semantic" />
            <el-option label="分隔符分块" value="separator" />
            <el-option label="父子块" value="parent_child" />
            <el-option label="RAGFlow 语义" value="ragflow_semantic" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showUrlDialog = false">取消</el-button>
        <el-button type="primary" @click="submitUrlIngest" :loading="urlSubmitting">提交摄入</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="showAclDialog"
      :title="`权限管理 - ${selectedKB?.name || ''}`"
      width="600px"
      top="8vh"
    >
      <el-divider content-position="left">已授权列表</el-divider>
      <el-table :data="acls" v-loading="aclsLoading" stripe size="small" empty-text="暂无授权记录">
        <el-table-column prop="grantee_uid" label="用户 ID" min-width="180" show-overflow-tooltip />
        <el-table-column label="角色" width="140">
          <template #default="{ row }">
            <el-tag size="small" :type="row.role === 'admin' ? 'danger' : row.role === 'write' ? 'warning' : 'info'">
              {{ row.role }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="granted_at" label="授权时间" width="180" />
        <el-table-column label="操作" width="100" fixed="right">
          <template #default="{ row }">
            <el-button link size="small" type="danger" @click="revokeAcl(row.grantee_uid)">撤销</el-button>
          </template>
        </el-table-column>
      </el-table>

      <el-divider content-position="left">新增授权</el-divider>
      <el-form :inline="true" :model="aclGrantForm">
        <el-form-item label="用户 ID">
          <el-input v-model="aclGrantForm.grantee_uid" placeholder="输入目标用户 uid" style="width: 220px" />
        </el-form-item>
        <el-form-item label="角色">
          <el-select v-model="aclGrantForm.role" style="width: 140px">
            <el-option v-for="opt in aclRoleOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="grantAcl" :loading="aclGranting">授权</el-button>
        </el-form-item>
      </el-form>
    </el-dialog>

    <el-dialog
      v-model="showPreviewDialog"
      :title="`文件预览 - ${previewResult?.filename || ''}`"
      width="820px"
      top="5vh"
      :close-on-click-modal="true"
    >
      <div v-loading="previewLoading" style="min-height: 240px">
        <div v-if="previewResult" class="preview-meta">
          <el-tag size="small" type="info">{{ previewResult?.content_type }}</el-tag>
          <span v-if="previewResult?.file_size != null" class="meta-item">
            {{ (previewResult?.file_size / 1024).toFixed(1) }} KB
          </span>
          <span v-if="previewResult?.chunk_count != null" class="meta-item">
            {{ previewResult?.chunk_count }} 分块
          </span>
          <el-tag v-if="previewResult?.truncated" size="small" type="warning" effect="plain">
            已截断 (前 200KB)
          </el-tag>
        </div>

        <el-alert
          v-if="previewResult && !previewResult.supported && !previewLoading"
          :title="previewResult?.message || '暂不支持预览'"
          type="warning"
          show-icon
          :closable="false"
          style="margin-top: 12px"
        />

        <pre
          v-else-if="previewResult?.preview_type === 'text' && previewResult.content"
          class="preview-text"
        >{{ previewResult?.content }}</pre>

        <div
          v-else-if="previewResult?.preview_type === 'binary' && previewResult?.data_uri"
          class="preview-binary"
        >
          <img
            v-if="previewResult?.media_type?.startsWith('image/')"
            :src="previewResult?.data_uri"
            :alt="previewResult?.filename"
            class="preview-img"
          />
          <div v-else class="preview-binary-fallback">
            <div class="binary-icon">📄</div>
            <p>二进制文件 ({{ previewResult?.media_type || 'unknown' }})</p>
            <el-button size="small" @click="handleDownload({ id: previewResult?.file_id, filename: previewResult?.filename } as KnowledgeFile)">
              下载文件
            </el-button>
          </div>
        </div>
      </div>
    </el-dialog>

    <el-dialog
      v-model="showGraphDialog"
      title="知识图谱"
      width="820px"
      top="4vh"
    >
      <div v-loading="graphLoading" class="graph-container">
        <div class="graph-meta">
          <el-tag size="small">节点 {{ graphNodes.length }}</el-tag>
          <el-tag size="small" type="info">关系 {{ graphEdges.length }}</el-tag>
          <el-tag
            v-if="graphNodes.length > 0 && graphEdges.length === 0"
            size="small" type="warning" effect="plain"
          >仅有节点，暂无关系</el-tag>
        </div>
        <svg
          v-if="graphNodes.length > 0"
          :width="graphSvgSize.w"
          :height="graphSvgSize.h"
          class="graph-svg"
        >
          <g>
            <line
              v-for="(edge, idx) in graphEdges"
              :key="'e' + idx"
              :x1="graphNodes.find(n => n.id === edge.source)?.x ?? 0"
              :y1="graphNodes.find(n => n.id === edge.source)?.y ?? 0"
              :x2="graphNodes.find(n => n.id === edge.target)?.x ?? 0"
              :y2="graphNodes.find(n => n.id === edge.target)?.y ?? 0"
              stroke="#c0c4cc"
              stroke-width="1.2"
              marker-end="url(#arrow)"
            />
          </g>
          <g>
            <defs>
              <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                <path d="M 0 0 L 10 5 L 0 10 z" fill="#c0c4cc" />
              </marker>
            </defs>
            <g v-for="node in graphNodes" :key="node.id" :transform="`translate(${node.x ?? 0}, ${node.y ?? 0})`">
              <circle r="18" :fill="graphNodeColor(node.type)" stroke="#fff" stroke-width="2" />
              <text
                y="34" text-anchor="middle" font-size="11" fill="#303133"
                :title="node.name"
              >{{ node.name && node.name.length > 16 ? node.name.slice(0, 16) + '…' : node.name }}</text>
            </g>
          </g>
        </svg>
        <el-empty v-else-if="!graphLoading" description="暂无可视化图谱数据" />
      </div>
    </el-dialog>

    <el-dialog
      v-model="showBenchmarkDialog"
      title="RAG Benchmark 评测集"
      width="860px"
      top="4vh"
    >
      <div class="benchmark-toolbar">
        <span>目标 KB：{{ selectedKB?.name }}</span>
        <div class="benchmark-params">
          <span>题目数：</span>
          <el-input-number v-model="benchmarkMaxQuestions" :min="5" :max="100" :step="5" size="small" style="width:100px" />
          <el-button type="primary" size="small" @click="runBenchmark" :loading="benchmarkLoading" style="margin-left:8px">
            重新生成
          </el-button>
        </div>
      </div>

      <div v-if="benchmarkLoading" style="min-height:200px;display:flex;align-items:center;justify-content:center">
        <el-icon class="is-loading" :size="24"><Loading /></el-icon>
        <span style="margin-left:8px">正在生成 benchmark 评测集，请稍候…</span>
      </div>

      <div v-else-if="benchmarkResult && benchmarkResult.total_questions > 0">
        <el-alert
          :title="`共生成 ${benchmarkResult.total_questions} 道评测题`"
          type="success" show-icon :closable="false" style="margin-bottom:12px"
        />
        <el-table :data="benchmarkResult.questions" stripe size="default" max-height="55vh">
          <el-table-column type="index" label="#" width="50" align="center" />
          <el-table-column label="题目" min-width="260" show-overflow-tooltip>
            <template #default="{ row }">
              <div class="bq-query">{{ row.query }}</div>
            </template>
          </el-table-column>
          <el-table-column label="参考答案" min-width="200" show-overflow-tooltip>
            <template #default="{ row }">
              <div class="bq-answer">{{ row.answer }}</div>
            </template>
          </el-table-column>
          <el-table-column label="难度" width="80" align="center">
            <template #default="{ row }">
              <el-tag
                :type="difficultyTag(row.difficulty).type as any"
                size="small"
                effect="plain"
              >{{ difficultyTag(row.difficulty).text }}</el-tag>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <el-empty v-else-if="benchmarkResult?.total_questions === 0" description="未能生成评测题" />
    </el-dialog>

    <el-dialog
      v-model="showSearchDialog"
      title="多知识库并行检索"
      width="920px"
      top="3vh"
    >
      <div class="search-toolbar">
        <el-input
          v-model="searchQuery"
          placeholder="输入查询词，支持跨知识库联合检索"
          clearable
          @keyup.enter="runSearch"
          class="search-input"
        >
          <template #append>
            <el-button :loading="searchLoading" type="primary" @click="runSearch">检索</el-button>
          </template>
        </el-input>
        <div class="search-config">
          <el-select v-model="searchStrategy" placeholder="策略" size="small" style="width:130px">
            <el-option label="混合 (默认)" value="hybrid" />
            <el-option label="向量" value="vector" />
            <el-option label="BM25" value="bm25" />
            <el-option label="混合 + Rerank" value="hybrid_rerank" />
            <el-option label="图谱" value="graph" />
            <el-option label="混合 + 图谱" value="hybrid_graph" />
          </el-select>
          <el-input-number v-model="searchTopK" :min="3" :max="50" :step="5" size="small" style="width:100px" />
        </div>
      </div>

      <el-form label-width="70px" size="small" style="margin-top:10px">
        <el-form-item label="目标 KB">
          <el-select
            v-model="selectedKbIds"
            multiple
            collapse-tags
            collapse-tags-tooltip
            placeholder="选择要检索的知识库"
            style="width:100%"
          >
            <el-option v-for="kb in kbs" :key="kb.id" :label="kb.name" :value="kb.id" />
          </el-select>
        </el-form-item>
      </el-form>

      <div v-if="searchLoading" style="min-height:180px;display:flex;align-items:center;justify-content:center">
        <el-icon class="is-loading" :size="24"><Loading /></el-icon>
        <span style="margin-left:8px">正在检索…</span>
      </div>

      <div v-else-if="searchResults.length > 0">
        <el-alert
          :title="`共检索到 ${searchResults.length} 条结果`"
          type="info" show-icon :closable="false" style="margin-bottom:12px"
        />
        <el-table :data="searchResults" stripe size="default" max-height="55vh">
          <el-table-column type="index" label="#" width="50" align="center" />
          <el-table-column label="来源 KB" width="140">
            <template #default="{ row }">
              <el-tag size="small" effect="plain">{{ kbNameById(row.kb_id) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="内容" min-width="300" show-overflow-tooltip>
            <template #default="{ row }">
              <div class="bq-answer">{{ row.content }}</div>
            </template>
          </el-table-column>
          <el-table-column label="Final" width="80" align="right">
            <template #default="{ row }">{{ formatScore(row.final_score) }}</template>
          </el-table-column>
          <el-table-column label="Vector" width="80" align="right">
            <template #default="{ row }">{{ formatScore(row.dense_score) }}</template>
          </el-table-column>
          <el-table-column label="BM25" width="80" align="right">
            <template #default="{ row }">{{ formatScore(row.sparse_score) }}</template>
          </el-table-column>
          <el-table-column label="Graph" width="80" align="right">
            <template #default="{ row }">{{ formatScore(row.graph_score) }}</template>
          </el-table-column>
        </el-table>
      </div>

      <el-empty v-else-if="searchQuery && !searchLoading" description="未检索到相关内容" />
      <el-empty v-else description="输入查询词后开始检索" />
    </el-dialog>
  </div>
</template>

<style lang="scss" scoped>

:deep(.kb-detail-card .el-table) {
  .el-table__expand-column { display: none !important; }
  .el-table__header th.el-table__expand-column { display: none !important; width: 0 !important; padding: 0 !important; }
  .el-table__header .cell .el-table__expand-icon { display: none !important; }
  .el-table__body-wrapper .el-table__expand-icon { display: none !important; }
}

.kb-name-cell {
  display: flex;
  align-items: center;
  gap: 4px;
  user-select: none;
}
.kb-expand-icon {
  width: 16px;
  height: 16px;
  font-size: 14px;
  color: #606266;
  flex-shrink: 0;
  border-radius: 3px;
  transition: background-color 0.15s;
  &:hover { background: #e8e8e8; color: #303133; }
}
.kb-expand-placeholder {
  width: 16px;
  flex-shrink: 0;
  display: inline-block;
}

.kb-page {
  padding: 16px;
  height: 100%;
  width: 100%;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.stats-row { flex-shrink: 0; margin-bottom: 12px !important; }
.main-row { flex: 1 1 auto; min-height: 0; display: flex; overflow: hidden; margin-left: -8px !important; margin-right: -8px !important; }
.main-row > .el-col { height: 100%; overflow: hidden; padding-left: 8px !important; padding-right: 8px !important; }
.kb-list-card, .kb-detail-card {
  height: 100%;
  display: flex;
  flex-direction: column;
  :deep(.el-card__header) { flex-shrink: 0; }
  :deep(.el-card__body) { flex: 1 1 auto; min-height: 0; overflow: auto; }
}
.kb-list-card { min-height: 0; }
.stat-card { text-align: center; }
.webhook-response {
  max-height: 240px;
  overflow: auto;
  background: #f5f7fa;
  border-radius: 4px;
  padding: 12px;
  font-size: 12px;
  line-height: 1.5;
  color: #303133;
  margin: 0;
}
.toolbar { display: flex; justify-content: space-between; align-items: center; }
.kb-detail-toolbar {
  display: flex; flex-direction: column; align-items: stretch; gap: 10px;
}
.kb-detail-title {
  font-size: 15px; font-weight: 600; color: #303133; line-height: 1.4;
  word-break: break-all;
}
.actions { display: flex; gap: 8px; flex-wrap: wrap; }

.kb-list { padding: 4px 0; }
.kb-item {
  position: relative;
  padding: 12px;
  margin-bottom: 8px;
  border-radius: 8px;
  cursor: pointer;
  border: 1px solid transparent;
  transition: all 0.15s;
  &:hover { background: #f5f7fa; }
  &.active {
    background: #ecf5ff;
    border-color: #409eff;
  }
}
.kb-name { font-size: 14px; font-weight: 600; color: #303133; margin-bottom: 6px; }
.kb-meta { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
.kb-stats { display: flex; gap: 10px; font-size: 12px; color: #909399; }
.kb-desc { font-size: 12px; color: #606266; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.kb-delete { position: absolute; top: 8px; right: 8px; }

.tasks-card { margin-top: 16px; }

.kb-drop-active {
  border: 2px dashed #409eff;
  border-radius: 6px;
  background: #ecf5ff;
  transition: all 0.2s;
}

:deep(.row-drop-target) {
  background-color: #d1ecf1 !important;
  outline: 2px dashed #409eff;
  outline-offset: -2px;
}
:deep(.row-drop-target td) {
  background-color: #d1ecf1 !important;
}

.file-thumb {
  width: 32px; height: 32px; border-radius: 6px;
  object-fit: cover; cursor: zoom-in;
  border: 1px solid #ebeef5; background: #f5f7fa;
  flex-shrink: 0;
}

.kb-empty-card {
  min-height: 600px;
  display: flex;
  align-items: center;
  justify-content: center;
}
.hint-text {
  font-size: 12px;
  color: #909399;
  margin-left: 8px;
}

:deep(.row-selected-folder) {
  background-color: #ecf5ff !important;
}
:deep(.row-selected-folder td) {
  background-color: #ecf5ff !important;
}
.preview-meta {
  display: flex; align-items: center; gap: 12px; margin-bottom: 12px;
  .meta-item { font-size: 12px; color: #606266; }
}
.preview-text {
  background: #f5f7fa; border: 1px solid #e4e7ed; border-radius: 6px;
  padding: 16px; max-height: 55vh; overflow: auto;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 13px; line-height: 1.6; white-space: pre-wrap; word-break: break-word;
  color: #303133; margin: 0;
}
.preview-binary { text-align: center; padding: 12px 0; }
.preview-img { max-width: 100%; max-height: 55vh; border-radius: 4px; }
.preview-binary-fallback { padding: 40px 0; color: #909399;
  .binary-icon { font-size: 56px; margin-bottom: 12px; }
  p { font-size: 14px; margin: 0 0 16px; }
}
</style>