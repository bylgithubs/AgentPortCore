import { engineClient } from '../utils/request'
import type { EngineHealth, RunRequest, RunResponse, RunSummary, AgentInfo, RunEventItem, PlanState, PlanStateResponse, PlanModifierRequest, PlanModifierResponse, SharedContextResponse, ExecutionTraceResponse, RollbackRequest, RollbackResponse, PlanListResponse, PlanDetailResponse } from '../types'

export const engineApi = {
  health: () => engineClient.get<EngineHealth>('/health').then(r => r.data),

  createRun: (req: RunRequest) =>
    engineClient.post<RunResponse>('/v1/runs', req).then(r => r.data),

  getRun: (id: string) =>
    engineClient.get<RunResponse>(`/v1/runs/${id}`).then(r => r.data),

  listRuns: (threadId: string, limit = 50) =>
    engineClient
      .get<RunSummary[]>('/v1/runs', { params: { thread_id: threadId, limit } })
      .then(r => r.data),

  cancelRun: (id: string, reason?: string) =>
    engineClient
      .post(`/v1/runs/${id}/cancel`, null, { params: { reason } })
      .then(r => r.data),

  listRunEvents: (id: string, limit = 100) =>
    engineClient
      .get<RunEventItem[]>(`/v1/runs/${id}/events`, { params: { limit } })
      .then(r => r.data),

  listAgents: () =>
    engineClient.get<{ agents: AgentInfo[] }>('/v1/agents').then(r => r.data),

  getAgent: (slug: string) =>
    engineClient.get<AgentInfo>(`/v1/agents/${slug}`).then(r => r.data),

  streamRun: (runId: string, onEvent: (event: any, eventName?: string) => void, resumeFrom?: number) => {
    const url = `/api/engine/v1/runs/${runId}/events`
    const params = resumeFrom !== undefined ? `resume_from_seq=${resumeFrom}` : ''
    const fullUrl = params ? `${url}?${params}` : url

    const es = new EventSource(fullUrl)
    const handle = (eventName: string) => (e: MessageEvent) => {
      let data: any = e.data
      try { data = JSON.parse(e.data) } catch { /* raw string */ }
      onEvent(data, eventName)
    }
    const eventNames = [
      'message', 'agent_start', 'agent_end',
      'run_created', 'run_started', 'run_completed', 'run_failed', 'run_cancelled', 'run_interrupted',
      'step_created', 'step_started', 'step_completed', 'step_failed',
      'chat_model_stream', 'loading', 'assistant_message', 'chat_model_end',
      'tool_start', 'tool_end', 'custom',
    ]
    eventNames.forEach(name => es.addEventListener(name, handle(name)))
    return () => es.close()
  },
}
export const flowApi = {
  list: () => engineClient.get<{ flows: any[] }>('/v1/flows').then(r => r.data),

  get: (flowId: string, version?: string) =>
    engineClient.get<any>(`/v1/flows/${flowId}`, { params: { version } }).then(r => r.data),

  create: (req: any) =>
    engineClient.post<any>('/v1/flows', req).then(r => r.data),

  update: (flowId: string, req: any) =>
    engineClient.put<any>(`/v1/flows/${flowId}`, req).then(r => r.data),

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
      es = new EventSource(buildUrl())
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
}