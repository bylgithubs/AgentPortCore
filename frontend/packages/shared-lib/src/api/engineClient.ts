import { engineClient, withAccessToken } from '../utils/request'
import type { EngineHealth, RunRequest, RunResponse, RunSummary, AgentInfo, AgentConfigInstance, RunEventItem, PlanState, PlanStateResponse, PlanModifierRequest, PlanModifierResponse, SharedContextResponse, ExecutionTraceResponse, RollbackRequest, RollbackResponse, PlanListResponse, PlanDetailResponse, KnowledgeBase, KnowledgeFile, KnowledgeIngestTask, KnowledgeCreateRequest, KnowledgeUpdateRequest } from '../types'

export interface PlatformConfig {
  tenant_mode: string
  scheduler_mode: string
  distributed_backend: string
  router_strategy: string
  router_embedding_weight: number
  router_keyword_weight: number
  swarm_mode: 'on' | 'off'
  hybrid_search_enabled: boolean
  checkpoint_enabled: boolean
  checkpoint_store: string
  mcp_enabled: boolean
  a2a_enabled: boolean
  agui_enabled: boolean
  llm_replan_enabled: boolean
  dag_persistence_enabled: boolean
  agent_market_enabled: boolean
  max_parallel_runs: number
  max_concurrent_runs_per_user: number
  otel_exporter: string
  dynamic_agent_registration: boolean
}

export interface AdminStats {
  total_runs: number
  active_runs: number
  total_users: number
  total_projects: number
  total_kbs: number
  total_threads: number
  plans_created: number
  total_instances: number
  uptime_seconds: number
}

export const engineApi = {
  health: () => engineClient.get<EngineHealth>('/health').then(r => r.data),

  getConfig: () => engineClient.get<PlatformConfig>('/v1/config').then(r => r.data),

  getAdminStats: () => engineClient.get<AdminStats>('/v1/admin/stats').then(r => r.data),

  createRun: (req: RunRequest) =>
    engineClient.post<RunResponse>('/v1/runs', req).then(r => r.data),

  getRun: (id: string) =>
    engineClient.get<RunResponse>(`/v1/runs/${id}`).then(r => r.data),

  listRuns: (threadId: string, limit = 50) =>
    engineClient
      .get<{ runs: RunSummary[] }>(`/v1/threads/${threadId}/runs`)
      .then(r => r.data),

  listAllRuns: (opts?: { uid?: string; thread_id?: string; status?: string; limit?: number; offset?: number }) =>
    engineClient
      .get<{ runs: RunSummary[]; total: number; count: number }>('/v1/runs', { params: opts })
      .then(r => r.data),

  cancelRun: (id: string, reason?: string) =>
    engineClient
      .post(`/v1/runs/${id}/cancel`, null, { params: { reason } })
      .then(r => r.data),

  resumeRun: (id: string, opts?: { checkpointThreadId?: string; uid?: string }) =>
    engineClient
      .post<{ resumed: boolean; from_checkpoint: boolean; checkpoint_id: string | null }>(
        `/v1/runs/${id}/resume`,
        {
          uid: opts?.uid ?? 'default-user',
          checkpoint_thread_id: opts?.checkpointThreadId ?? null,
        }
      )
      .then(r => r.data),

  mergeBlackboardMemory: (runId: string, agentId?: string) =>
    engineClient
      .post<{ run_id: string; merged_entries: number }>(
        `/v1/blackboard/${runId}/merge-memory`,
        agentId ? { agent_id: agentId } : {}
      )
      .then(r => r.data),

  listRunEvents: (id: string, limit = 100) =>
    engineClient
      .get<{ events: RunEventItem[]; total_events: number }>(`/v1/runs/${id}/events/replay`, { params: { limit } })
      .then(r => r.data.events ?? []),

  listAgents: () =>
    engineClient.get<AgentInfo[]>('/v1/agents').then(r => r.data),

  listVisibleInstances: (tenantId: string, userId: string, groupId: string) =>
    engineClient.post<AgentConfigInstance[]>('/v1/agent-configs/list-visible', {
      tenant_id: tenantId,
      user_id: userId,
      group_ids: [groupId],
    }).then(r => r.data),

  createInstance: (payload: {
    manifest_slug: string
    tenant_id: string
    owner_user_id: string
    config_overrides?: Record<string, any>
    share_scope?: 'private' | 'group' | 'tenant' | 'public'
    is_subagent?: boolean
  }) =>
    engineClient.post<AgentConfigInstance>('/v1/agent-configs', payload).then(r => r.data),

  getInstance: (instanceId: string) =>
    engineClient.get<{
      instance_id: string
      manifest_slug: string
      tenant_id: string
      owner_user_id: string
      config_overrides: Record<string, any>
      version: string
      share_scope: string
      is_default: boolean
    }>(`/v1/agent-configs/${instanceId}`).then(r => r.data),

  deleteInstance: (instanceId: string) =>
    engineClient.delete(`/v1/agent-configs/${instanceId}`).then(r => r.data),

  updateInstance: (instanceId: string, payload: {
    config_overrides?: Record<string, any>
    share_scope?: 'private' | 'group' | 'tenant' | 'public'
    expected_version?: string
  }) =>
    engineClient.put<{ instance_id: string; version: string }>(`/v1/agent-configs/${instanceId}`, payload).then(r => r.data),

  setDefaultInstance: (tenantId: string, instanceId: string) =>
    engineClient.put(`/v1/agent-configs/${instanceId}/set-default`, { tenant_id: tenantId }).then(r => r.data),

  streamRun: (
    runId: string,
    onEvent: (event: any, eventName?: string) => void,
    resumeFrom?: number,
    options?: { maxRetries?: number; onStatus?: (s: 'connecting' | 'open' | 'closed' | 'error') => void }
  ) => {
    const baseURL = engineClient.defaults.baseURL || ''
    const url = `${baseURL}/v1/runs/${runId}/events`
    let lastSeq = resumeFrom ?? -1
    let es: EventSource | null = null
    let retryCount = 0
    let closed = false
    const maxRetries = options?.maxRetries ?? 10

    const buildUrl = () => {
      const p = lastSeq >= 0 ? `resume_from_seq=${lastSeq}` : ''
      return p ? `${url}?${p}` : url
    }

    const connect = () => {
      if (closed) return
      options?.onStatus?.('connecting')
      es = new EventSource(withAccessToken(buildUrl()))
      const handle = (eventName: string) => (e: MessageEvent) => {
        let data: any = e.data
        try {
          data = JSON.parse(e.data)
          if (data?.seq !== undefined) lastSeq = data.seq
        } catch { /* raw string */ }
        onEvent(data, eventName)
      }
      const eventNames = [
        'message', 'agent_start', 'agent_end',
        'run_created', 'run_started', 'run_completed', 'run_failed', 'run_cancelled', 'run_interrupted',
        'step_created', 'step_started', 'step_completed', 'step_failed',
        'chat_model_stream', 'loading', 'assistant_message', 'chat_model_end',
        'reasoning_stream', 'tool_start', 'tool_end', 'custom',
        'approval_required', 'approval_resumed',
        'system_warning',
      ]
      eventNames.forEach(name => es!.addEventListener(name, handle(name)))
      es.onopen = () => { retryCount = 0; options?.onStatus?.('open') }
      es.onerror = () => {
        if (closed) return
        options?.onStatus?.('error')
        if (es) es.close()
        es = null
        retryCount++
        if (retryCount > maxRetries) { options?.onStatus?.('closed'); return }
        const delay = Math.min(2000 * 2 ** (retryCount - 1), 30000)
        setTimeout(connect, delay)
      }
    }

    connect()
    return () => { closed = true; if (es) es.close(); es = null; options?.onStatus?.('closed') }
  },

  listThreads: (uid = 'default-user', limit = 50) =>
    engineClient.get<{ threads: any[] }>('/v1/threads', { params: { uid, limit } }).then(r => r.data),

  getThread: (threadId: string, uid = 'default-user') =>
    engineClient.get<any>(`/v1/threads/${threadId}`, { params: { uid } }).then(r => r.data),

  renameThread: (threadId: string, title: string, uid = 'default-user') =>
    engineClient.post<any>(`/v1/threads/${threadId}/rename`, { title, uid }).then(r => r.data),

  deleteThread: (threadId: string, uid = 'default-user') =>
    engineClient.delete<{ ok: boolean; thread_id: string }>(`/v1/threads/${threadId}`, { params: { uid } }).then(r => r.data),

  pinThread: (threadId: string, pinned: boolean, uid = 'default-user') =>
    engineClient.post<{ ok: boolean; thread_id: string; is_pinned: boolean }>(`/v1/threads/${threadId}/pin`, { pinned }, { params: { uid } }).then(r => r.data),

  listThreadMessages: (threadId: string, uid = 'default-user') =>
    engineClient.get<{ messages: any[] }>(`/v1/threads/${threadId}/messages`, { params: { uid } }).then(r => r.data),

  deleteThreadMessage: (threadId: string, messageId: number, uid = 'default-user') =>
    engineClient.delete<{ ok: boolean; message_id: number }>(`/v1/threads/${threadId}/messages/${messageId}`, { params: { uid } }).then(r => r.data),

  rollbackThread: (threadId: string, messageId: number, uid = 'default-user') =>
    engineClient.post<{ ok: boolean; thread_id: string; deleted_count: number }>(`/v1/threads/${threadId}/rollback`, { message_id: messageId }, { params: { uid } }).then(r => r.data),

  listThreadRuns: (threadId: string, uid = 'default-user', limit = 20) =>
    engineClient.get<any[]>(`/v1/threads/${threadId}/runs`, { params: { uid, limit } }).then(r => r.data),

  uploadMultimodal: (file: File, uid = 'default-user') => {
    const form = new FormData()
    form.append('file', file)
    form.append('uid', uid)
    return engineClient.post<any>('/v1/multimodal/upload', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    }).then(r => r.data)
  },

  approveApproval: (requestId: string, comment?: string) =>
    engineClient.post<any>(`/v1/hitl/approvals/${requestId}/approve`, comment ? { comment } : {}).then(r => r.data),

  rejectApproval: (requestId: string, comment?: string) =>
    engineClient.post<any>(`/v1/hitl/approvals/${requestId}/reject`, comment ? { comment } : {}).then(r => r.data),

  getMultimodalObjectUrl: (key: string, uid = 'default-user') =>
    `/api/engine/v1/multimodal/object/${encodeURIComponent(key)}?uid=${encodeURIComponent(uid)}`,

  listParallelGroups: () =>
    engineClient.get<any[]>('/v1/parallel-groups').then(r => r.data),

  updateParallelGroup: (groupid: string, payload: {
    name?: string; description?: string; strategy?: string;
    agent_slugs?: string[]; tool_acl?: Record<string, any>;
    enabled?: boolean; priority?: number;
  }) => engineClient.put<any>(`/v1/parallel-groups/${groupid}`, payload).then(r => r.data),

  listAgentPrompts: () =>
    engineClient.get<any[]>('/v1/agent-prompts').then(r => r.data),

  updateAgentPrompt: (promptId: string, payload: {
    prompt_template?: string; is_active?: boolean;
  }) => engineClient.put<any>(`/v1/agent-prompts/${promptId}`, payload).then(r => r.data),
}
export const flowApi = {
  list: () => engineClient.get<{ flows: any[] }>('/v1/flows').then(r => r.data),

  get: (flowId: string, version?: string) =>
    engineClient.get<any>(`/v1/flows/${flowId}`, { params: { version } }).then(r => r.data),

  create: (req: any) =>
    engineClient.post<any>('/v1/flows', req).then(r => r.data),

  update: (flowId: string, req: any) =>
    engineClient.put<any>(`/v1/flows/${flowId}`, req).then(r => r.data),

  publish: (flowId: string, version?: string) =>
    engineClient.post<any>(`/v1/flows/${flowId}/publish`, null, { params: { version } }).then(r => r.data),

  delete: (flowId: string, version?: string) =>
    engineClient.delete(`/v1/flows/${flowId}`, { params: { version } }).then(r => r.data),

  run: (flowId: string, req: any) =>
    engineClient.post<any>(`/v1/flows/${flowId}/run`, req).then(r => r.data),
}

export const portApi = {
  getPlanState: (planId: string) =>
    engineClient.get<PlanStateResponse>(`/v1/plans/${planId}/state`).then(r => r.data),

  setPlanState: (planId: string, state: PlanState) =>
    engineClient.put(`/v1/plans/${planId}/state`, null, { params: { state } }).then(r => r.data),

  insertPlanStep: (planId: string, req: PlanModifierRequest) =>
    engineClient.post<PlanModifierResponse>(`/v1/plans/${planId}/steps`, req).then(r => r.data),

  deletePlanStep: (planId: string, stepId: string) =>
    engineClient.delete<PlanModifierResponse>(`/v1/plans/${planId}/steps/${stepId}`).then(r => r.data),

  reorderPlanSteps: (planId: string, newOrder: string[]) =>
    engineClient.put(`/v1/plans/${planId}/steps/reorder`, { new_order: newOrder }).then(r => r.data),

  replacePlanStep: (planId: string, stepId: string, req: PlanModifierRequest) =>
    engineClient.put<PlanModifierResponse>(`/v1/plans/${planId}/steps/${stepId}`, req).then(r => r.data),

  readSharedContext: (runId: string, key?: string) =>
    engineClient.get<SharedContextResponse>(`/v1/shared-context/${runId}`, { params: { key } }).then(r => r.data),

  writeSharedContext: (runId: string, req: { key: string; value: any; writer: string; expected_version?: number | null }) =>
    engineClient.post(`/v1/shared-context/${runId}`, req).then(r => r.data),

  getExecutionTrace: (sessionId: string) =>
    engineClient.get<ExecutionTraceResponse>(`/v1/execution-trace/${sessionId}`).then(r => r.data),

  getTraceViewLinks: (traceId: string) =>
    engineClient
      .get<{
        trace_id: string
        run_id: string
        otel_trace_id: string
        exists_in_tracer: boolean
        links: Record<string, string>
      }>(`/v1/trace-view/${traceId}`)
      .then(r => r.data),

  rollback: (req: RollbackRequest) =>
    engineClient.post<RollbackResponse>('/v1/rollback', req).then(r => r.data),

  listPlans: (params?: { status?: string; complexity?: string; limit?: number; offset?: number }) =>
    engineClient.get<PlanListResponse>('/v1/plans', { params }).then(r => r.data),

  getPlanDetail: (planId: string) =>
    engineClient.get<PlanDetailResponse>(`/v1/plans/${planId}`).then(r => r.data),

  streamPlanEvents: (
    planId: string,
    onEvent: (event: any) => void,
    resumeFrom?: number,
    options?: { maxRetries?: number; onStatus?: (s: 'connecting' | 'open' | 'closed' | 'error') => void }
  ) => {
    const baseURL = engineClient.defaults.baseURL || ''
    const url = `${baseURL}/v1/plans/${planId}/events`
    let lastSeq = resumeFrom ?? -1
    let es: EventSource | null = null
    let retryCount = 0
    let closed = false
    const maxRetries = options?.maxRetries ?? 10

    const buildUrl = () => {
      const p = lastSeq >= 0 ? `resume_from_seq=${lastSeq}` : ''
      return p ? `${url}?${p}` : url
    }

    const connect = () => {
      if (closed) return
      options?.onStatus?.('connecting')
      es = new EventSource(withAccessToken(buildUrl()))
      es.onmessage = (e) => {
        try {
          const evt = JSON.parse(e.data)
          if (evt?.seq !== undefined) lastSeq = evt.seq
          onEvent(evt)
        } catch {
          onEvent({ data: e.data })
        }
      }
      es.onopen = () => {
        retryCount = 0
        options?.onStatus?.('open')
      }
      es.onerror = () => {
        if (closed) return
        options?.onStatus?.('error')
        if (es) es.close()
        es = null
        retryCount++
        if (retryCount > maxRetries) {
          options?.onStatus?.('closed')
          return
        }
        const delay = Math.min(2000 * 2 ** (retryCount - 1), 30000)
        setTimeout(connect, delay)
      }
    }

    connect()
    return () => {
      closed = true
      if (es) { es.close(); es = null }
      options?.onStatus?.('closed')
    }
  },

  uploadMultimodal: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return engineClient.post<{ public_url?: string; url?: string; mime_type?: string; content_type?: string }>(
      '/v1/multimodal/upload', form, { headers: { 'Content-Type': 'multipart/form-data' } }
    ).then(r => r.data)
  },

  getPlanMemoryStats: () =>
    engineClient.get<any>('/v1/dynamic/plan-memory/stats').then(r => r.data),

  applyPlanFeedback: (req: { plan_id: string; score: number; comment?: string }) =>
    engineClient.post<{ success: boolean; plan_id: string; score: number }>('/v1/plan-memory/feedback', req).then(r => r.data),

  getCapabilityGraphDump: () =>
    engineClient.get<any>('/v1/dynamic/capability-graph/dump').then(r => r.data),
  getDynamicSwitches: () =>
    engineClient.get<any>("/v1/dynamic/switches").then(r => r.data),
  getPhaseSwitches: () =>
    engineClient.get<any>("/v1/dynamic/phase-switches").then(r => r.data),}

export const knowledgeApi = {
  listKBs: (uid = 'default-user') =>
    engineClient.get<KnowledgeBase[]>('/v1/knowledge/kbs', { params: { uid } }).then(r => r.data),

  getKB: (kbId: string, uid = 'default-user') =>
    engineClient.get<KnowledgeBase>(`/v1/knowledge/kbs/${kbId}`, { params: { uid } }).then(r => r.data),

  createKB: (req: KnowledgeCreateRequest & { uid?: string }) =>
    engineClient.post<KnowledgeBase>('/v1/knowledge/kbs', req).then(r => r.data),

  updateKB: (kbId: string, req: KnowledgeUpdateRequest & { uid?: string }) =>
    engineClient.put<KnowledgeBase>(`/v1/knowledge/kbs/${kbId}`, req).then(r => r.data),

  deleteKB: (kbId: string, uid = 'default-user') =>
    engineClient.delete(`/v1/knowledge/kbs/${kbId}`, { params: { uid } }).then(r => r.data),

  listFiles: (kbId: string, uid = 'default-user') =>
    engineClient.get<KnowledgeFile[]>(`/v1/knowledge/kbs/${kbId}/files`, { params: { uid } }).then(r => r.data),

  getTree: (kbId: string, uid = 'default-user') =>
    engineClient.get<KnowledgeFile[]>(`/v1/knowledge/kbs/${kbId}/tree`, { params: { uid } }).then(r => r.data),

  uploadFile: (kbId: string, file: File, chunkingStrategy?: string, parentId?: string, uid = 'default-user') => {
    const form = new FormData()
    form.append('file', file)
    if (chunkingStrategy) form.append('chunking_strategy', chunkingStrategy)
    if (parentId) form.append('parent_id', parentId)
    form.append('uid', uid)
    return engineClient.post<{ task_id: string; status: string; kb_id: string; original_filename: string; staged_path: string }>(
      `/v1/knowledge/kbs/${kbId}/upload`, form, { headers: { 'Content-Type': 'multipart/form-data' } }
    ).then(r => r.data)
  },

  uploadFilesBatch: (kbId: string, files: File[], opts?: { chunkingStrategy?: string; parentId?: string | null; uid?: string }) => {
    const { chunkingStrategy, parentId, uid = 'default-user' } = opts || {}
    const form = new FormData()
    for (const f of files) form.append('files', f)
    if (chunkingStrategy) form.append('chunking_strategy', chunkingStrategy)
    if (parentId) form.append('parent_id', parentId)
    form.append('uid', uid)
    return engineClient.post<{
      total: number
      success: number
      duplicate: number
      failed: number
      kb_id: string
      tasks: Array<{ filename: string; task_id?: string; file_id?: string; status: string }>
      errors: Array<{ filename: string; error: string }>
    }>(
      `/v1/knowledge/kbs/${kbId}/upload/batch`, form, { headers: { 'Content-Type': 'multipart/form-data' } }
    ).then(r => r.data)
  },

  deleteFile: (kbId: string, fileId: string, uid = 'default-user') =>
    engineClient.delete(`/v1/knowledge/kbs/${kbId}/files/${fileId}`, { params: { uid } }).then(r => r.data),

  getFileDownloadUrl: (kbId: string, fileId: string, uid = 'default-user') =>
    `/api/engine/v1/knowledge/kbs/${kbId}/files/${fileId}/download?uid=${encodeURIComponent(uid)}`,

  checkKbAccess: (kbId: string, capability = 'read', uid = 'default-user') =>
    engineClient.get<{ kb_id: string; capability: string; granted: boolean }>(
      `/v1/knowledge/kbs/${kbId}/acl-check`, { params: { capability, uid } }
    ).then(r => r.data.granted),

  reindexKB: (kbId: string, uid = 'default-user') =>
    engineClient.post(`/v1/knowledge/kbs/${kbId}/reindex`, null, { params: { uid } }).then(r => r.data),

  listIngestTasks: (kbId?: string, status?: string, uid = 'default-user', limit = 50) =>
    engineClient.get<KnowledgeIngestTask[]>('/v1/knowledge/ingest-tasks', { params: { kb_id: kbId, status, uid, limit } }).then(r => r.data),

  multiKBSearch: (
    kbIds: string[],
    query: string,
    topK = 10,
    retrievalStrategy?: 'vector' | 'bm25' | 'hybrid' | 'hybrid_rerank' | 'graph' | 'hybrid_graph',
    filters?: Record<string, any>,
    uid = 'default-user',
  ) => engineClient.post<Array<{
    chunk_id: string
    content: string
    kb_id?: string | null
    file_id?: string | null
    metadata?: Record<string, any>
    dense_score?: number | null
    sparse_score?: number | null
    graph_score?: number | null
    trgm_score?: number | null
    rrf_score?: number | null
    final_score?: number | null
    source?: string
  }>>('/v1/knowledge/search', {
    kb_ids: kbIds, query, top_k: topK, retrieval_strategy: retrievalStrategy, filters, uid,
  }).then(r => r.data),

  searchInKB: (
    kbId: string,
    query: string,
    topK = 10,
    retrievalStrategy?: 'vector' | 'bm25' | 'hybrid' | 'hybrid_rerank' | 'graph' | 'hybrid_graph',
    filters?: Record<string, any>,
    uid = 'default-user',
  ) => engineClient.post<Array<{
    chunk_id: string
    content: string
    kb_id?: string | null
    file_id?: string | null
    metadata?: Record<string, any>
    dense_score?: number | null
    sparse_score?: number | null
    graph_score?: number | null
    trgm_score?: number | null
    rrf_score?: number | null
    final_score?: number | null
    source?: string
  }>>('/v1/knowledge/search', {
    kb_ids: [kbId], query, top_k: topK, retrieval_strategy: retrievalStrategy, filters, uid,
  }).then(r => r.data),

  listFileChunks: (kbId: string, fileId: string, uid = 'default-user') =>
    engineClient.get<Array<{
      id: string
      kb_id: string
      file_id: string | null
      content: string
      chunk_index: number | null
      metadata: Record<string, any>
      version: number
      created_at: string
      updated_at: string
    }>>(`/v1/knowledge/kbs/${kbId}/files/${fileId}/chunks`, { params: { uid } }).then(r => r.data),

  updateChunk: (kbId: string, chunkId: string, payload: { content?: string; metadata?: Record<string, any> }, uid = 'default-user') =>
    engineClient.put(`/v1/knowledge/kbs/${kbId}/chunks/${chunkId}`, { ...payload, uid }).then(r => r.data),

  deleteChunk: (kbId: string, chunkId: string, uid = 'default-user') =>
    engineClient.delete(`/v1/knowledge/kbs/${kbId}/chunks/${chunkId}`, { params: { uid } }).then(r => r.data),

  listChunkVersions: (kbId: string, chunkId: string, uid = 'default-user') =>
    engineClient.get<Array<{
      id: string
      chunk_id: string
      version: number
      content: string
      metadata_snapshot: Record<string, any>
      created_at: string
    }>>(`/v1/knowledge/kbs/${kbId}/chunks/${chunkId}/versions`, { params: { uid } }).then(r => r.data),

  restoreChunkVersion: (kbId: string, chunkId: string, versionId: string, uid = 'default-user') =>
    engineClient.post(`/v1/knowledge/kbs/${kbId}/chunks/${chunkId}/versions/${versionId}/restore`, null, { params: { uid } }).then(r => r.data),

  generateBenchmark: (kbId: string, maxQuestions = 50, uid = 'default-user') =>
    engineClient
      .post<{ kb_id: string; count: number; questions: Array<{ id: string; query: string }> }>(
        `/v1/knowledge/${kbId}/benchmarks`,
        null,
        { params: { max_questions: maxQuestions, uid } },
      )
      .then(r => r.data),

  listBenchmarks: (kbId: string, uid = 'default-user', limit = 200) =>
    engineClient
      .get<any[]>(`/v1/knowledge/${kbId}/benchmarks`, { params: { uid, limit } })
      .then(r => r.data),

  listACLs: (kbId: string, uid = 'default-user') =>
    engineClient.get<Array<{ kb_id: string; grantee_uid: string; subject_type?: string; role: string; created_at?: string; granted_at?: string }>>(
      `/v1/knowledge/kbs/${kbId}/acls`, { params: { uid } }
    ).then(r => r.data),

  grantACL: (kbId: string, granteeUid: string, role: string, subjectType: 'user' | 'group' | 'tenant' = 'user', uid = 'default-user') =>
    engineClient.post<{ kb_id: string; grantee_uid: string; subject_type: string; role: string; created_at?: string }>(
      `/v1/knowledge/kbs/${kbId}/acls`, { grantee_uid: granteeUid, role, subject_type: subjectType, uid }
    ).then(r => r.data),

  revokeACL: (kbId: string, granteeUid: string, subjectType: 'user' | 'group' | 'tenant' = 'user', uid = 'default-user') =>
    engineClient.delete(`/v1/knowledge/kbs/${kbId}/acls/${granteeUid}`, { params: { subject_type: subjectType, uid } }).then(r => r.data),

  previewFile: (kbId: string, fileId: string, maxBytes = 204800, uid = 'default-user') =>
    engineClient.get<{
      kb_id: string; file_id: string; filename: string; content_type: string;
      file_size: number | null; chunk_count: number | null; source_path: string;
      supported: boolean; preview_type: 'text' | 'binary' | 'none'; message: string | null;
      content?: string; data_uri?: string; media_type?: string; truncated?: boolean;
    }>(`/v1/knowledge/kbs/${kbId}/files/${fileId}/preview`, { params: { max_bytes: maxBytes, uid } }).then(r => r.data),

  getKBGraph: (kbId: string, depth = 3, limit = 100, uid = 'default-user') =>
    engineClient.get<{ nodes: any[]; edges: any[]; kb_id?: string; status?: string; message?: string }>(
      `/v1/knowledge/kbs/${kbId}/graph`, { params: { depth, limit, uid } }
    ).then(r => r.data),

  createFolder: (kbId: string, data: { name: string; parent_id?: string | null }, uid = 'default-user') =>
    engineClient.post<any>(`/v1/knowledge/kbs/${kbId}/folders`, data, { params: { uid } }).then(r => r.data),

  listFolders: (kbId: string, parentId?: string | null, uid = 'default-user') =>
    engineClient.get<any[]>(`/v1/knowledge/kbs/${kbId}/folders/children`, { params: { parent_id: parentId, uid } }).then(r => r.data),

  deleteFolder: (kbId: string, folderId: string, uid = 'default-user') =>
    engineClient.delete<any>(`/v1/knowledge/kbs/${kbId}/folders/${folderId}`, { params: { uid } }).then(r => r.data),

  moveFolder: (kbId: string, folderId: string, targetParentId?: string | null, uid = 'default-user') =>
    engineClient.put<any>(`/v1/knowledge/kbs/${kbId}/folders/${folderId}/move`, null, {
      params: { target_parent_id: targetParentId, uid }
    }).then(r => r.data),

  ingestQueue: (kbId: string, filePath: string, chunkingStrategy?: string, parentId?: string | null, uid = 'default-user') =>
    engineClient.post<any>(`/v1/knowledge/kbs/${kbId}/ingest-queue`, null, {
      params: { file_path: filePath, chunking_strategy: chunkingStrategy, parent_id: parentId, uid }
    }).then(r => r.data),

  graphExtract: (kbId?: string, filePath?: string, text?: string, uid = 'default-user') =>
    engineClient.post<any>('/v1/knowledge/graph-extract', null, {
      params: { uid, kb_id: kbId, file_path: filePath, text }
    }).then(r => r.data),

  getReindexTasks: (kbId: string, uid = 'default-user', limit = 20) =>
    engineClient.get<any[]>(`/v1/knowledge/kbs/${kbId}/reindex`, { params: { uid, limit } }).then(r => r.data),

  getReindexTask: (kbId: string, taskId: string, uid = 'default-user') =>
    engineClient.get<any>(`/v1/knowledge/kbs/${kbId}/reindex/${taskId}`, { params: { uid } }).then(r => r.data),

  getStats: (uid = 'default-user') =>
    engineClient.get<{ kb_count?: number; total_chunks?: number; total_files?: number }>('/v1/knowledge/stats', { params: { uid } }).then(r => r.data),

  createChunks: (kbId: string, chunks: Array<{ content: string; metadata?: Record<string, any> }>, uid = 'default-user') =>
    engineClient.post<any>(`/v1/knowledge/kbs/${kbId}/chunks`, { chunks, uid }).then(r => r.data),
}

export const multimodalApi = {
  upload: (file: File, folder = 'general', uid = 'default-user') => {
    const form = new FormData()
    form.append('file', file)
    form.append('folder', folder)
    form.append('uid', uid)
    return engineClient.post<any>('/v1/multimodal/upload', form, { headers: { 'Content-Type': 'multipart/form-data' } }).then(r => r.data)
  },

  listObjects: (folder?: string, uid = 'default-user') =>
    engineClient.get<any[]>('/v1/multimodal/objects', { params: { folder, uid } }).then(r => r.data),

  getObject: (key: string, uid = 'default-user') =>
    engineClient.get<any>(`/v1/multimodal/object/${key}`, { params: { uid } }).then(r => r.data),

  deleteObject: (key: string, uid = 'default-user') =>
    engineClient.delete(`/v1/multimodal/object/${key}`, { params: { uid } }).then(r => r.data),
}

export const promptTemplateApi = {
  list: (uid = 'default-user', scene?: string) =>
    engineClient.get<{ templates: any[] }>('/v1/knowledge/prompt-templates', { params: { uid, scene } }).then(r => r.data),

  get: (templateId: string, uid = 'default-user') =>
    engineClient.get<any>(`/v1/knowledge/prompt-templates/${templateId}`, { params: { uid } }).then(r => r.data),

  create: (body: any, uid = 'default-user') =>
    engineClient.post<any>('/v1/knowledge/prompt-templates', { ...body, uid }).then(r => r.data),

  update: (templateId: string, body: any, uid = 'default-user') =>
    engineClient.put<any>(`/v1/knowledge/prompt-templates/${templateId}`, { ...body, uid }).then(r => r.data),

  delete: (templateId: string, uid = 'default-user') =>
    engineClient.delete(`/v1/knowledge/prompt-templates/${templateId}`, { params: { uid } }).then(r => r.data),

  getByScene: (scene: string, uid = 'default-user') =>
    engineClient.get<any>(`/v1/knowledge/prompt-templates/by-scene/${scene}`, { params: { uid } }).then(r => r.data),

  render: (body: any, uid = 'default-user') =>
    engineClient.post<{ rendered_prompt: string; template_id: string; scene: string }>('/v1/knowledge/prompt-templates/render', { ...body, uid }).then(r => r.data),
}

export const ingestStreamApi = {
  streamProgress: (taskId: string, callbacks: {
    onProgress?: (payload: any) => void;
    onCompleted?: (payload: any) => void;
    onFailed?: (payload: any) => void;
    onCancelled?: (payload: any) => void;
    onError?: (payload: any) => void;
  }, uid = 'default-user') => {
    const url = withAccessToken(`/api/engine/v1/knowledge/ingest-tasks/${taskId}/stream?uid=${encodeURIComponent(uid)}`)
    const es = new EventSource(url)

    es.addEventListener('progress', (e: MessageEvent) => {
      try { callbacks.onProgress?.(JSON.parse(e.data)) } catch { callbacks.onProgress?.(e.data) }
    })
    es.addEventListener('completed', (e: MessageEvent) => {
      try { callbacks.onCompleted?.(JSON.parse(e.data)) } catch { callbacks.onCompleted?.(e.data) }
      es.close()
    })
    es.addEventListener('failed', (e: MessageEvent) => {
      try { callbacks.onFailed?.(JSON.parse(e.data)) } catch { callbacks.onFailed?.(e.data) }
      es.close()
    })
    es.addEventListener('cancelled', (e: MessageEvent) => {
      try { callbacks.onCancelled?.(JSON.parse(e.data)) } catch { callbacks.onCancelled?.(e.data) }
      es.close()
    })
    es.addEventListener('error', (e: MessageEvent) => {
      try { callbacks.onError?.(JSON.parse(e.data)) } catch { callbacks.onError?.(e.data) }
    })

    es.onerror = () => { es.close() }
    return () => es.close()
  },
}

export interface AuthUser {
  uid: string
  username: string
  email: string | null
  phone: string | null
  tenant_id: string
  role: string
  app_id: string | null
  is_active: boolean
  created_at: string
  last_login_at: string | null
}

export interface AuthResponse {
  access_token: string
  refresh_token: string
  token_type: string
  expires_in: number
  user: AuthUser
}

export interface SendCodeRequest {
  target: string
  purpose: 'register' | 'login' | 'reset_password'
  client?: 'console' | `product-${string}`
}

export interface SendCodeResponse {
  sent: boolean
  expires_in: number
  resend_after: number
}

export interface RegisterRequest {
  username: string
  target: string
  code: string
  password: string
  tenant_id?: string
  client?: 'console' | `product-${string}`
}

export interface LoginRequest {
  identifier: string
  password?: string
  code?: string
  tenant_id?: string
  client?: 'console' | `product-${string}`
}

export interface ResetPasswordRequest {
  target: string
  code: string
  new_password: string
  tenant_id?: string
  client?: 'console' | `product-${string}`
}

export interface MfaStatusResponse {
  mfa_enabled: boolean
  recovery_codes_remaining?: number
}

export interface MfaEnrollRequest {
  password: string
}

export interface MfaEnrollResponse {
  secret: string
  otpauth_uri: string
}

export interface MfaActivateResponse {
  mfa_enabled?: boolean
  recovery_codes: string[]
}

export interface MfaVerifyRequest {
  mfa_challenge: string
  code: string
}

export interface MfaRecoveryCodesRequest {
  password: string
}

export interface MfaRecoveryCodesResponse {
  recovery_codes: string[]
  remaining: number
}

export interface MfaChallengeResponse {
  mfa_required: boolean
  mfa_challenge: string
  expires_in?: number
}

export type LoginResult = AuthResponse | MfaChallengeResponse

export const authApi = {
  sendCode: (req: SendCodeRequest) =>
    engineClient.post<SendCodeResponse>('/v1/auth/send-code', req).then(r => r.data),

  register: (req: RegisterRequest) =>
    engineClient.post<AuthResponse>('/v1/auth/register', req).then(r => r.data),

  login: (req: LoginRequest) =>
    engineClient.post<LoginResult>('/v1/auth/login', req).then(r => r.data),

  resetPassword: (req: ResetPasswordRequest) =>
    engineClient.post<{ reset: boolean; uid: string }>('/v1/auth/reset-password', req).then(r => r.data),

  refresh: (refreshToken: string) =>
    engineClient.post<AuthResponse>('/v1/auth/refresh', { refresh_token: refreshToken }).then(r => r.data),

  me: () => engineClient.get<AuthUser>('/v1/auth/me').then(r => r.data),

  mfaStatus: () => engineClient.get<MfaStatusResponse>('/v1/auth/mfa/status').then(r => r.data),

  mfaEnroll: (req: MfaEnrollRequest) =>
    engineClient.post<MfaEnrollResponse>('/v1/auth/mfa/enroll', req).then(r => r.data),

  mfaActivate: (req: { code: string }) =>
    engineClient.post<MfaActivateResponse>('/v1/auth/mfa/activate', req).then(r => r.data),

  mfaVerify: (req: MfaVerifyRequest) =>
    engineClient.post<AuthResponse>('/v1/auth/mfa/verify', req).then(r => r.data),

  mfaDisable: (req: { code: string }) =>
    engineClient.post<MfaStatusResponse>('/v1/auth/mfa/disable', req).then(r => r.data),

  mfaRecoveryCodes: (req: MfaRecoveryCodesRequest) =>
    engineClient.post<MfaRecoveryCodesResponse>('/v1/auth/mfa/recovery-codes', req).then(r => r.data),
}

export interface ListUsersParams {
  tenant_id: string
  limit?: number
  offset?: number
}

export const adminApi = {
  listUsers: (params: ListUsersParams) =>
    engineClient
      .get<AuthUser[]>('/v1/admin/users', {
        params: { tenant_id: params.tenant_id, limit: params.limit ?? 100, offset: params.offset ?? 0 },
      })
      .then(r => r.data),

  getUser: (uid: string) =>
    engineClient.get<AuthUser>(`/v1/admin/users/${encodeURIComponent(uid)}`).then(r => r.data),

  updateUserRole: (uid: string, role: string) =>
    engineClient
      .patch<AuthUser>(`/v1/admin/users/${encodeURIComponent(uid)}/role`, undefined, { params: { role } })
      .then(r => r.data),

  setUserActive: (uid: string, isActive: boolean) =>
    engineClient
      .patch<AuthUser>(`/v1/admin/users/${encodeURIComponent(uid)}/active`, undefined, {
        params: { is_active: isActive },
      })
      .then(r => r.data),

  deleteUser: (uid: string) =>
    engineClient.delete<void>(`/v1/admin/users/${encodeURIComponent(uid)}`).then(r => r.data),
}

export interface AuditLogItem {
  id: number | string
  event_type: string
  tenant_id: string | null
  uid: string | null
  resource_type: string | null
  resource_id: string | null
  action: string | null
  result: string | null
  layer: string | null
  metadata: Record<string, unknown> | null
  ip: string | null
  created_at: string | null
}

export interface AuditLogsResponse {
  items: AuditLogItem[]
  total: number
  limit: number
  offset: number
}

export const auditApi = {
  listLogs: (params?: {
    tenant_id?: string
    uid?: string
    event_type?: string
    layer?: string
    resource_type?: string
    action?: string
    limit?: number
    offset?: number
  }) =>
    engineClient.get<AuditLogsResponse>('/v1/audit/logs', { params }).then(r => r.data),
}