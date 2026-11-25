// =========================================
// Supervisor API Types (/v1/supervisor/*, /v3/supervisor/*)
// Manually maintained — legacy generator script gen_supervisor_types.py removed
// =========================================

export interface BatchReplanRequest {
  run_id: string;
  failed_nodes?: Record<string, unknown>[];
  dag_plan_id?: Record<string, unknown>;
  supervisor_hint?: string;
}

export interface BatchReplanResponse {
  run_id: string;
  total_nodes_processed?: number;
  conflicts?: string[];
  failed_groups?: string[];
  elapsed_ms?: number;
}

export interface CausalGraphResponse {
  plan_id: string;
  nodes?: Record<string, unknown>[];
  edges?: Record<string, unknown>[];
  warnings?: string[];
}

export interface CheckpointDeltaResponse {
  run_id: string;
  iteration: number;
  node_status_changes?: Record<string, unknown>;
  supervisor_decision?: Record<string, unknown>;
  elapsed_ms_at_snapshot?: number;
  created_at?: number;
  circuit_breaker_event?: Record<string, unknown>;
  execution_mode_snapshot?: Record<string, unknown>;
  available?: boolean;
}

export interface CheckpointSaveRequest {
  thread_id: string;
  checkpoint_id: string;
  state: Record<string, unknown>;
  full?: boolean;
}

export interface DynamicModeClassifyRequest {
  node_id: string;
  agent_slug?: Record<string, unknown>;
  current_mode?: string;
  node_latency_ms?: number;
  node_error_count?: number;
  dep_count?: number;
  has_critical_input?: boolean;
}

export interface DynamicModeDecisionResponse {
  node_id: string;
  mode: string;
  reason: string;
  confidence: number;
  is_change: boolean;
}

export interface FederationCircuitStateResponse {
  engine_id: string;
  agent_slug: string;
  circuit_state: string;
  failure_count?: number;
  success_count?: number;
  opened_at?: Record<string, unknown>;
  half_open_probe_count?: number;
}

export interface RouteDecisionResponse {
  primary_agent: string;
  plan: string;
  complexity_level: string;
  sub_agents?: Record<string, unknown>;
  need_verify?: boolean;
  complexity_confidence?: number;
  complexity_source?: string;
  instance_candidates?: Record<string, unknown>;
}

export interface WaveProgressResponse {
  run_id: string;
  total_nodes?: number;
  completed_count?: number;
  failed_count?: number;
  running_count?: number;
  pending_count?: number;
  total_waves?: number;
  current_wave?: number;
  progress_pct?: number;
  completed_nodes?: string[];
  failed_nodes?: string[];
  running_nodes?: string[];
  pending_nodes?: string[];
}