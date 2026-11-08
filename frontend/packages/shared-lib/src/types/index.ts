export * from './agentportcore.gen'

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
  thread_id: string | null
  uid: string
  agent_slug: string
  instance_id?: string | null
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
  finished_at: string | null
  created_at: string
  updated_at: string
}

export interface RunSummary {
  id: string
  thread_id: string | null
  agent_slug: string
  status: RunStatus
  attempt_count: number
  created_at: string
}

export interface RunRequest {
  uid: string
  message: string | Record<string, any>[]
  thread_id?: string | null
  instance_id?: string | null
  agent_slug?: string | null
  project_id?: number | null
  plan_type?: 'direct' | 'sequential' | 'plan_execute' | 'full_orchestration' | null
  plan_data?: Record<string, any> | null
  agent_context?: Record<string, any> | null
  content_blocks?: Record<string, any>[] | null
  metadata?: Record<string, any> | null
}

export interface AgentConfigInstance {
  instance_id: string
  manifest_slug: string
  manifest_name: string
  version: string
  description?: string | null
  icon_url?: string | null
  is_default: boolean
  is_owner: boolean
  share_scope: 'private' | 'department' | 'tenant' | 'public'
  is_subagent: boolean
  capabilities?: string[]
  supported_plan_levels?: string[]
  can_orchestrate?: boolean
  is_subagent_capable?: boolean
  exposes_as_tool?: boolean
}

export interface VisibleInstancesRequest {
  tenant_id: string
  user_id: string
  department_id: string
}

export interface AgentInfo {
  id: string
  agent_slug: string
  name: string
  description: string
  capabilities: string[]
  supported_plan_levels: string[]
  can_orchestrate: boolean
  is_subagent_capable: boolean
  exposes_as_tool: boolean
  max_subagent_depth: number
}

export interface RunEventItem {
  seq: number
  event_type: string
  payload: any
  run_id: string
  thread_id: string
  created_at: string | null
}
export type PlanState = 'pending' | 'executing' | 'paused' | 'completed' | 'failed' | 'interrupted'

export interface PlanStateResponse {
  plan_id: string
  state: PlanState
}

export interface PlanModifierRequest {
  step_id: string
  step: Record<string, any>
  after_step_id?: string | null
}

export interface PlanModifierResponse {
  success: boolean
  step_id?: string | null
  message?: string | null
}

export interface PlanOrderRequest {
  new_order: string[]
}

export interface SharedContextResponse {
  run_id: string
  key?: string | null
  value?: any
  all_entries: Record<string, any>
}

export interface ExecutionTraceResponse {
  session_id: string
  trace: Record<string, any>
}

export interface RollbackRequest {
  plan_id: string
  checkpoint: string
}

export interface RollbackResponse {
  success: boolean
  plan_id: string
  checkpoint?: string | null
}

export type PlanStatus = 'pending' | 'executing' | 'paused' | 'completed' | 'failed' | 'interrupted'
export type StepStatus = 'pending' | 'running' | 'completed' | 'failed' | 'skipped' | 'paused'

export interface PlanListItem {
  plan_id: string
  tenant_id: string
  status: PlanStatus
  plan_type?: string | null
  complexity_level?: string | null
  verify_step_id?: string | null
  n_steps: number
  created_at?: string | null
  updated_at?: string | null
}

export interface PlanStepDetail {
  step_id: string
  agent?: string | null
  description?: string | null
  action?: string | null
  status: StepStatus
  depends_on: string[]
  wave: number
  result: Record<string, any>
  error?: string | null
  latency_ms?: number | null
  metadata: Record<string, any>
}

export interface PlanListResponse {
  plans: PlanListItem[]
  total: number
  limit: number
  offset: number
}

export interface PlanDetailResponse {
  plan_id: string
  tenant_id: string
  status: PlanStatus
  plan_type?: string | null
  complexity_level?: string | null
  verify_step_id?: string | null
  waves: any[]
  metadata: Record<string, any>
  steps: PlanStepDetail[]
  created_at?: string | null
  updated_at?: string | null
  planner_source?: string | null
  planner_reasoning?: string | null
  baseline_plan_id?: string | null
  baseline_similarity?: number | null
  build_strategy?: string | null
  replan_checkpoints?: Record<string, any>[]
}

export interface PlanEventItem {
  event: string
  data: Record<string, any>
}

export interface KnowledgeBase {
  id: string
  name: string
  description?: string | null
  collection_name: string
  file_count: number
  chunk_count: number
  embedding_model: string
  embedding_dim: number
  is_deleted: boolean
  created_at: string
  updated_at: string
  extra_metadata?: Record<string, any> | null
  capabilities?: string[]
}

export interface KnowledgeFile {
  id: string
  kb_id: string
  filename: string
  source_path?: string | null
  content_type: string
  status: string
  file_size?: number | null
  content_hash?: string | null
  chunk_count: number
  token_count: number
  parent_id?: string | null
  is_folder: boolean
  version: number
  error_message?: string | null
  created_at: string
  updated_at: string
  children?: KnowledgeFile[] | null
}

export interface KnowledgeIngestTask {
  id: string
  kb_id: string
  status: string
  file_path: string
  file_name?: string | null
  file_id?: string | null
  chunks_written: number
  error_message?: string | null
  retry_count: number
  progress_percent: number
  created_at?: string | null
}

export interface KnowledgeCreateRequest {
  name: string
  description?: string | null
  embedding_model?: string | null
  collection_name?: string | null
  extra_metadata?: Record<string, any> | null
}

export interface KnowledgeUpdateRequest {
  name?: string | null
  description?: string | null
  embedding_model?: string | null
  extra_metadata?: Record<string, any> | null
}

export interface ObjectStoreStatus {
  configured: string
  actual: string
  degraded: boolean
}

export interface ExtendedHealthResponse {
  status: 'ok' | 'degraded'
  service: string
  version: string
  uptime_seconds: number
  active_runs: number
  database: 'ok' | 'unavailable' | 'degraded'
  scheduler: 'ok' | 'unavailable'
  object_store?: ObjectStoreStatus | null
}

export * from './ports'

export * from '../mocks/fake_ports'