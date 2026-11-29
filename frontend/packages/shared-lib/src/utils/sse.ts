import { withAccessToken } from './request'

export interface SSEEvent {
  seq: number
  event_type: string
  payload: Record<string, any>
  ts: number
}

export interface SSESubscribeOptions {
  runId: string
  resumeFromSeq?: number
  onEvent: (evt: SSEEvent) => void
  onError?: (err: Error) => void
  onOpen?: () => void
  onClose?: () => void
}

const API_BASE = '/api/engine'

export function subscribeRunEvents(opts: SSESubscribeOptions): () => void {
  const params = new URLSearchParams()
  if (opts.resumeFromSeq != null) params.set('resume_from_seq', String(opts.resumeFromSeq))
  const url = withAccessToken(`${API_BASE}/v1/runs/${opts.runId}/events${params.toString() ? '?' + params.toString() : ''}`)

  const es = new EventSource(url)

  es.onmessage = (raw: MessageEvent) => {
    let parsed: any
    try {
      parsed = JSON.parse(raw.data)
    } catch {
      opts.onEvent({
        seq: Number(raw.lastEventId) || 0,
        event_type: 'raw',
        payload: { raw: raw.data },
        ts: Date.now(),
      })
      return
    }

    if (parsed && typeof parsed === 'object' && 'event_type' in parsed && 'payload' in parsed) {
      opts.onEvent({
        seq: Number(parsed.seq) || Number(raw.lastEventId) || 0,
        event_type: String(parsed.event_type),
        payload: parsed.payload || {},
        ts: Date.now(),
      })
    } else {
      opts.onEvent({
        seq: Number(raw.lastEventId) || 0,
        event_type: 'message',
        payload: parsed,
        ts: Date.now(),
      })
    }
  }

  es.onopen = () => opts.onOpen?.()
  es.onerror = () => {
    opts.onError?.(new Error('SSE connection error'))
    try { es.close() } catch { /* noop */ }
    opts.onClose?.()
  }

  return () => {
    try { es.close() } catch { /* noop */ }
    opts.onClose?.()
  }
}

export const DAG_EVENT_TYPES = new Set([
  'dag_plan',
  'dag_wave_start',
  'dag_node_start',
  'dag_node_completed',
  'dag_node_failed',
  'dag_replan_triggered',
  'dag_plan_updated',
  'dag_plan_complete',
])

export function isDAGEvent(evt: SSEEvent): boolean {
  return DAG_EVENT_TYPES.has(evt.event_type)
}