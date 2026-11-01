export interface CapabilitySpec {
    capability_key: string
    description: string
    supported_inputs?: string[]
    supported_outputs?: string[]
    complexity_levels?: string[]
    required_tools?: string[]
}

export type PricingTier = "free" | "basic" | "premium" | "enterprise"

export interface ManifestV2 {
    slug: string
    name: string
    description?: string
    capability_specs?: CapabilitySpec[]
    pricing_tier?: PricingTier
    estimated_cost_per_run?: number
    supported_complexity_levels?: string[]
    max_latency_ms?: number
    capability_dependencies?: string[]
}

export interface PlanCompilerValidation {
    validated: boolean
    total_errors: number
    total_warnings: number
    topology_valid?: boolean
    causal_order_valid?: boolean
    capability_match_valid?: boolean
    security_valid?: boolean
    errors?: string[]
    warnings?: string[]
}

export interface PlanCompilerOptimization {
    balanced_parallelism?: number
    estimated_cost_usd?: number
    estimated_total_latency_ms?: number
    latency_reduction_pct?: number
    optimized_waves?: number
    total_cost_usd?: number
}

export interface CompiledPlan {
    validation: PlanCompilerValidation
    optimization: PlanCompilerOptimization
    waves?: CompiledWave[]
    strict_mode: boolean
}

export interface CompiledWave {
    wave_index: number
    parallelism: number
    node_count: number
    cost_estimate?: number
}

export type MatchType = "exact_spec" | "fuzzy_spec" | "semantic_fallback"

export interface CapabilityMatchResult {
    candidate_slug: string
    match_type: MatchType
    capability_key?: string
    similarity_score?: number
    cost_delta?: number
    latency_delta_ms?: number
    historical_success_rate?: number
    combined_score: number
}

export interface SelfReflectionReport {
    wave_index: number
    iteration: number
    suggested_action: string
    confidence: number
    summary: string
    meta_cognition_score?: number
    qualitative_notes?: string[]
    should_override_decision(threshold: number): boolean
}

export interface DirectHandoffRequest {
    source_agent_slug: string
    target_capability: string
    context_query?: string
    depth_limit?: number
    exclude_slugs?: string[]
}

export interface DirectHandoffResult {
    handoff_available: boolean
    direct_target_slug?: string
    confidence?: number
    handoff_reason?: string
    route_path?: string[]
}

export interface PlanTreeNodeView {
    node_id: string
    agent_slug?: string
    wave_index?: number
    status?: string
    sub_plan_id?: string
    children?: PlanTreeNodeView[]
}

export interface PlanTreeView {
    root: PlanTreeNodeView
    total_nodes: number
    total_waves: number
    max_depth: number
    sub_plan_count: number
}

export interface DagChaosReport {
    scenarios_injected: number
    failures_injected: number
    delays_injected: number
    failed_nodes?: string[]
    delayed_nodes?: Record<string, number>
}

export interface CostBudgetAllocation {
    wave_index: number
    token_budget: number
    cost_budget_usd?: number
    overrun_detected: boolean
    overrun_pct?: number
}

export interface ProtocolAlignmentReport {
    agent_cards_enriched: number
    mcp_tools_enriched: number
    ag_ui_events_mapped: number
    bridge_type?: string
}