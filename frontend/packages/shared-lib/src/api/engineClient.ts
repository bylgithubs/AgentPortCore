import { engineClient } from '../utils/request'
import type { EngineHealth, RunRequest, RunResponse, RunSummary, AgentInfo, RunEventItem } from '../types'

export const engineApi = {
  health: () => engineClient.get<EngineHealth>('/health').then(r => r.data),

  createRun: (req: RunRequest) =>
    engineClient.post<RunResponse>('/api/v1/runs', req).then(r => r.data),

  getRun: (id: string) =>
    engineClient.get<RunResponse>(`/api/v1/runs/${id}`).then(r => r.data),

  listRuns: (threadId: string, limit = 50) =>
    engineClient
      .get<RunSummary[]>('/api/v1/runs', { params: { thread_id: threadId, limit } })
      .then(r => r.data),

  cancelRun: (id: string, reason?: string) =>
    engineClient
      .post(`/api/v1/runs/${id}/cancel`, null, { params: { reason } })
      .then(r => r.data),

  listRunEvents: (id: string, limit = 100) =>
    engineClient
      .get<RunEventItem[]>(`/api/v1/runs/${id}/events`, { params: { limit } })
      .then(r => r.data),

  listAgents: () =>
    engineClient.get<{ agents: AgentInfo[] }>('/api/v1/agents').then(r => r.data),

  getAgent: (slug: string) =>
    engineClient.get<AgentInfo>(`/api/v1/agents/${slug}`).then(r => r.data),

  streamRun: (runId: string, onEvent: (event: any) => void, resumeFrom?: number) => {
    const url = `/api/engine/api/v1/runs/${runId}/stream`
    const params = resumeFrom !== undefined ? `resume_from_seq=${resumeFrom}` : ''
    const fullUrl = params ? `${url}?${params}` : url

    const es = new EventSource(fullUrl)
    es.onmessage = (e) => {
      try {
        onEvent(JSON.parse(e.data))
      } catch {
        onEvent({ data: e.data })
      }
    }
    return () => es.close()
  },
}