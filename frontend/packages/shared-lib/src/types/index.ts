export * from './agenthexcore.gen'

export interface EngineHealth {
  engine_slug: string
  status: string
  scheduler_running: boolean
  active_workers: number
  queued_runs: number
  active_runs: number
  db_ok: boolean
  version: string
}

export type RunStatus =
  | 'queued'
  | 'running'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'interrupted'

export interface RunResponse {
  id: string
  conversation_thread_id: string
  uid: string
  agent_slug: string
  status: RunStatus
  run_type: string
  attempt_count: number
  max_retries: number
  owner_worker_id: string | null
  cancel_requested: boolean
  checkpoint_thread_id: string | null
  input_payload: Record<string, any>
  execution_history: any[]
  token_usage: Record<string, number>
  error_type: string | null
  error_message: string | null
  started_at: string | null
  ended_at: string | null
  created_at: string
  updated_at: string
}

export interface RunSummary {
  id: string
  conversation_thread_id: string
  agent_slug: string
  status: RunStatus
  attempt_count: number
  created_at: string
}

export interface RunRequest {
  conversation_thread_id: string
  uid: string
  agent_slug: string
  input: Record<string, any>
  project_id?: number | null
  runtime_scope_id?: string | null
  max_retries?: number | null
  parent_run_id?: string | null
  parent_thread_id?: string | null
}

export interface AgentInfo {
  id: string
  agent_slug: string
  name: string
  description: string
  capabilities: string[]
  system_prompt: string
  tools: any[]
  memory_scope: string
  risk_level: string
  version: string
  is_active: boolean
}

export interface RunEventItem {
  seq: number
  event_type: string
  payload: any
  run_id: string
  thread_id: string
  created_at: string | null
}