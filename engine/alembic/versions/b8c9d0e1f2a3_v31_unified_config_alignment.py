"""v31_unified_config_alignment — 对齐实施方案文档第五节配置结构.

将文档定义的 22 个配置组的所有配置项作为独立 config_key 写入
unified_runtime_config 表, 使配置结构与文档一致.

策略: ON CONFLICT (config_group, config_key) DO NOTHING
  - 不覆盖现有配置, 仅补充缺失项
  - 保留现有嵌套结构(如 security.gate), 同时添加文档定义的扁平结构
"""
from __future__ import annotations

import json
from typing import Any, Sequence, Union

from alembic import op
from sqlalchemy.sql import text

revision: str = "b8c9d0e1f2a3"
down_revision: Union[str, None] = "a7b8c9d0e1f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_CONFIGS: list[tuple[str, str, Any]] = [
    # ── planning ──
    ("planning", "max_iterations", {"L1": 1, "L2": 3, "L3": 5, "L4": 8}),
    ("planning", "preflight", {
        "enabled": True,
        "token_estimate_base": {"L1": 500, "L2": 1500, "L3": 4000, "L4": 10000},
        "plan_simulation": True,
        "auto_correction": True,
        "execution_deviation_threshold": 0.05,
        "tool_health_simulation": True,
        "resource_simulation": {
            "enabled": True,
            "max_concurrent_per_task": 5,
            "estimated_memory_mb_per_task": 256,
        },
        "critical_path_identification": True,
    }),
    ("planning", "param_schema_validation", True),
    ("planning", "config_snapshot_enabled", True),
    ("planning", "confidence_gate", {
        "enabled": True,
        "min_confidence": 0.85,
        "max_iterations": 2,
        "iteration_fallback": "degrade_to_linear",
        "weights": {"coverage": 0.3, "constraint_satisfaction": 0.3, "executability": 0.4},
    }),
    ("planning", "plan_execution_correlation", {
        "enabled": True,
        "deviation_record_threshold": 0.1,
        "feedback_to_plan_memory": True,
        "auto_apply_correction_threshold": 0.3,
    }),
    ("planning", "complexity_adaptive_planning", {
        "enabled": True,
        "decomposition_depth": {"L1": 1, "L2": 2, "L3": 3, "L4": 4},
        "constraint_strictness": {"L1": "relaxed", "L2": "standard", "L3": "strict", "L4": "strict"},
        "preflight_level": {"L1": "basic", "L2": "standard", "L3": "full", "L4": "full"},
    }),
    ("planning", "task_decomposition", {
        "max_atomic_actions_per_task": 3,
        "hierarchical_levels": ["L1", "L2", "L3", "L4"],
        "implicit_dependency_detection": True,
        "boundary_clarity_check": True,
        "boundary_coverage_check": True,
        "overlap_detection": True,
        "hierarchical_convergence": {"enabled": True, "max_expansion_per_level": 4},
        "data_flow_validation": True,
    }),
    ("planning", "constraint_modeling", {
        "constraint_types": ["time", "resource", "permission", "compliance", "cost"],
        "constraint_conflict_strategy": "degrade",
        "branch_topology_validation": True,
        "long_chain_min_steps": 8,
        "constraint_priority": {"compliance": 1, "permission": 2, "time": 3, "resource": 4, "cost": 5},
        "degrade_order": ["cost", "resource", "time"],
        "constraint_satisfaction_rate_target": 0.95,
        "branch_merge_strategy": "all_required",
        "long_chain_segmentation": {
            "enabled": True,
            "max_steps_per_segment": 4,
            "segment_checkpoint": True,
            "segment_quality_gate": True,
            "fail_fast": True,
        },
    }),
    ("planning", "conflict_management", {
        "detection_enabled": True,
        "conflict_types": ["circular_dependency", "resource_contention", "goal_conflict", "data_conflict"],
        "resolution_strategies": {
            "circular_dependency": "replan",
            "resource_contention": "serialize_or_replan",
            "goal_conflict": "arbitrate_by_priority",
            "data_conflict": "negotiate_then_replan",
        },
        "max_resolution_attempts": 3,
        "arbitration_priority": ["compliance", "permission", "business_goal"],
        "correctness_recheck": True,
        "data_conflict_detection": {
            "field_level_consistency_check": True,
            "numeric_tolerance": 0.01,
            "schema_mismatch_detection": True,
            "cross_agent_result_validation": True,
            "detection_coverage_target": 0.95,
        },
        "strategy_fallback_chain": {
            "enabled": True,
            "chains": {
                "replan": ["replan", "serialize", "interrupt_human"],
                "serialize": ["serialize", "replan", "interrupt_human"],
                "arbitrate": ["arbitrate", "negotiate", "replan", "interrupt_human"],
                "negotiate": ["negotiate", "arbitrate", "replan", "interrupt_human"],
            },
        },
        "escalation": {
            "auto_escalate_on_exhausted": True,
            "human_review_on_goal_conflict": True,
            "partial_acceptance_allowed": True,
        },
    }),
    ("planning", "knowledge_sharing", {
        "enabled": True,
        "shared_store": "postgres_store",
        "propagation_latency_ms": 100,
        "consistency_level": "strong",
        "cache_invalidation_on_write": True,
    }),

    # ── clarification ──
    ("clarification", "enabled", True),
    ("clarification", "max_rounds", 2),
    ("clarification", "max_questions_per_round", 3),
    ("clarification", "clarity_threshold", 0.6),
    ("clarification", "clarity_trigger_accuracy", 0.9),
    ("clarification", "implicit_constraint_keywords", {
        "compliance": ["合规", "审计", "监管", "隐私", "数据保护"],
        "permission": ["权限", "授权", "审批", "访问控制"],
        "business": ["SLA", "上线", "生产", "回滚", "灰度"],
    }),
    ("clarification", "implicit_constraint_categories", ["compliance", "permission", "business_rule"]),
    ("clarification", "question_quality_check", True),
    ("clarification", "convergence_strategy", "best_effort"),
    ("clarification", "context_constraint_extraction", {"enabled": True, "history_window": 10}),
    ("clarification", "question_redundancy_check", True),

    # ── plan_memory ──
    ("plan_memory", "enabled", True),
    ("plan_memory", "reuse_threshold", 0.85),
    ("plan_memory", "candidate_limit", 50),
    ("plan_memory", "embedding_cache", {
        "enabled": True,
        "backend": "redis",
        "ttl_seconds": 86400,
        "similarity_dedup_threshold": 0.95,
    }),

    # ── model_routing ──
    ("model_routing", "L1", {"model": "gpt-4o-mini", "temperature": 0.1, "fallbacks": ["gpt-4o-mini"]}),
    ("model_routing", "L2", {"model": "gpt-4o-mini", "temperature": 0.1, "fallbacks": ["gpt-4o"]}),
    ("model_routing", "L3", {"model": "gpt-4o", "temperature": 0.1, "fallbacks": ["gpt-4o-mini"]}),
    ("model_routing", "L4", {"model": "gpt-4o", "temperature": 0.1, "fallbacks": ["gpt-4o"]}),

    # ── tool_execution ──
    ("tool_execution", "max_concurrent", 10),
    ("tool_execution", "result_cache_enabled", True),
    ("tool_execution", "large_result_threshold_bytes", 1048576),
    ("tool_execution", "rate_limit", {"enabled": True, "default_qps": 10}),
    ("tool_execution", "circuit_breaker", {"failure_threshold": 5, "cool_down_seconds": 60}),
    ("tool_execution", "retry", {
        "max_attempts": 3,
        "base_delay_seconds": 1,
        "max_delay_seconds": 30,
        "jitter": True,
        "retry_on": ["timeout", "rate_limit", "transient_error"],
    }),
    ("tool_execution", "pii_sanitization", True),
    ("tool_execution", "health_check", {
        "enabled": True,
        "interval_seconds": 60,
        "timeout_seconds": 5,
        "unhealthy_threshold": 3,
        "auto_refresh_schema_on_mismatch": True,
    }),

    # ── security ──
    ("security", "high_risk_actions", [
        "delete", "drop", "remove", "truncate",
        "grant", "revoke",
        "modify", "alter", "change",
        "copy", "exfiltrate", "dump",
        "shutdown", "reboot", "restart",
    ]),
    ("security", "pii_patterns", {
        "phone": r"\b1[3-9]\d{9}\b",
        "email": r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b",
        "id_card": r"\b\d{17}[\dXx]\b",
        "bank_card": r"\b\d{16,19}\b",
        "ip": r"\b(?:\d{1,3}\.){3}\d{1,3}\b",
        "api_key": r"(?i)sk-[A-Za-z0-9]{16,}",
        "password": r"(?i)(password|passwd|pwd|secret|token)['\"\s:=]+['\"][^'\"]{3,}['\"]",
    }),
    ("security", "human_review_on_high_risk", True),
    ("security", "audit_retention_days", 180),
    ("security", "audit_hot_storage_days", 30),
    ("security", "audit_hash_chain", True),
    ("security", "data_privacy", {
        "transport_encryption": {
            "enabled": True,
            "tls_min_version": "1.2",
            "enforce_internal": True,
            "enforce_external": True,
        },
        "data_retention_minimization": {
            "enabled": True,
            "intermediate_result_ttl_seconds": 3600,
            "delete_on_task_complete": True,
            "sensitive_data_in_memory_only": True,
        },
        "masking_level": {"default": "full", "internal": "partial", "partner": "full", "external": "hash"},
    }),
    ("security", "permission_isolation", {
        "tool_level": True,
        "row_level": True,
        "field_level": True,
        "field_level_masking": {
            "enabled": True,
            "rules": [
                {"field": "phone", "mask": "partial", "roles": ["viewer"]},
                {"field": "email", "mask": "partial", "roles": ["viewer"]},
                {"field": "id_card", "mask": "full", "roles": ["viewer", "operator"]},
                {"field": "bank_card", "mask": "full", "roles": ["viewer", "operator"]},
            ],
        },
        "permission_change_realtime": True,
        "permission_cache_ttl_seconds": 5,
    }),

    # ── quality_gate ──
    ("quality_gate", "min_score", 0.7),
    ("quality_gate", "checks", {
        "completeness": True,
        "relevance": True,
        "format": True,
        "safety": True,
        "no_hallucination": True,
        "token_budget": True,
    }),
    ("quality_gate", "max_correction_attempts", 2),

    # ── token_budget ──
    ("token_budget", "global_limit", 1000000),
    ("token_budget", "task_allocation", {"L1": 0.1, "L2": 0.2, "L3": 0.3, "L4": 0.4}),
    ("token_budget", "transfer_remaining", True),
    ("token_budget", "overdraft_degradation", {
        "enabled": True,
        "model_downgrade_order": ["L4", "L3", "L2"],
        "skip_non_critical_tasks": True,
        "return_partial_on_exhausted": True,
    }),
    ("token_budget", "budget_control", {
        "per_task_budget_limit": True,
        "per_tenant_budget_limit": True,
        "auto_intercept_on_overrun": True,
        "realtime_dashboard": True,
        "alert_threshold_percent": 80,
    }),
    ("token_budget", "cost_growth_control", {
        "linear_growth_enforced": True,
        "max_cost_per_complexity_tier": {"L1": 5000, "L2": 15000, "L3": 50000, "L4": 150000},
        "model_differentiation_coverage": 0.8,
        "simple_task_cheap_model_min_score": 0.7,
    }),

    # ── resilience ──
    ("resilience", "heartbeat_interval_seconds", 30),
    ("resilience", "heartbeat_timeout_seconds", 120),
    ("resilience", "sla_budget_seconds", {"L1": 30, "L2": 120, "L3": 300, "L4": 600}),
    ("resilience", "task_hard_timeout", {
        "enabled": True,
        "L1": 60,
        "L2": 180,
        "L3": 600,
        "L4": 1200,
        "on_timeout": "return_partial",
    }),
    ("resilience", "long_running_stability", {
        "long_task_threshold_seconds": 3600,
        "segmental_checkpoint": True,
        "segmental_checkpoint_interval_seconds": 300,
        "progress_persistence": True,
        "heartbeat_for_long_task": True,
        "resume_on_failure": True,
        "max_resume_attempts": 3,
        "long_task_success_rate_target": 0.95,
    }),
    ("resilience", "oscillation_detection", {
        "max_no_improvement": 3,
        "fallback_on_oscillation": True,
        "detection_window_tasks": 5,
        "oscillation_rate_threshold": 0.03,
        "max_replan_rounds_avg": 1.2,
        "return_to_original_plan_detection": True,
        "deterministic_fallback_path": "linear_serial",
    }),
    ("resilience", "environment_adaptation", {
        "schema_change_auto_refresh": True,
        "schema_change_replan": True,
        "api_health_probe_interval_seconds": 60,
        "dependency_health_probe_interval_seconds": 60,
        "downstream_capability_auto_adjust": True,
        "business_rule_change_adaptation": {
            "enabled": True,
            "rule_source": "pg_runtime_config",
            "rule_change_channel": "business_rule_change",
            "replan_on_rule_change": True,
            "rule_version_check_seconds": 30,
        },
        "adaptation_min_success_rate": 0.8,
    }),
    ("resilience", "exception_handling", {
        "classification_enabled": True,
        "max_replan_seconds": 10,
        "strategies": {
            "tool_failure": {"action": "retry_with_backoff", "max_retries": 3, "fallback": "replace_tool"},
            "agent_error": {"action": "reassign_agent", "fallback": "downgrade_model"},
            "data_exception": {"action": "replan_subtree", "fallback": "skip_and_continue"},
            "external_dependency_failure": {"action": "use_cached_or_degrade", "fallback": "interrupt_for_human"},
        },
    }),
    ("resilience", "failure_prediction", {
        "enabled": True,
        "signal_sources": ["tool_health_history", "agent_latency_trend", "data_quality_score", "dependency_status"],
        "prediction_window_seconds": 30,
        "high_risk_threshold": 0.7,
        "preemptive_actions": {
            "tool_failure_risk": "pre_switch_alternate_tool",
            "agent_overload_risk": "pre_reassign_to_least_loaded",
            "data_quality_risk": "pre_validate_upstream",
            "dependency_degraded": "pre_use_cached_or_degrade",
        },
        "prediction_accuracy_min": 0.85,
    }),
    ("resilience", "checkpoint_retention", {
        "max_age_hours": 168,
        "max_count_per_thread": 100,
        "compaction_enabled": True,
        "cleanup_interval_seconds": 3600,
    }),

    # ── request_dedup ──
    ("request_dedup", "enabled", True),
    ("request_dedup", "ttl_seconds", 300),
    ("request_dedup", "backend", "redis"),
    ("request_dedup", "key_fields", ["tenant_id", "query_hash"]),
    ("request_dedup", "return_cached_on_hit", True),

    # ── distributed ──
    ("distributed", "enabled", False),
    ("distributed", "checkpoint_backend", "postgres"),
    ("distributed", "coordination_lock", "pg_advisory_lock"),
    ("distributed", "worker_pool_size", 4),
    ("distributed", "task_claim_ttl_seconds", 300),
    ("distributed", "deadlock_detection", {
        "lock_timeout_seconds": 10,
        "max_retry_attempts": 3,
        "fallback_to_serial": True,
    }),
    ("distributed", "split_brain_protection", {
        "fencing_token_enabled": True,
        "lock_renew_interval_seconds": 15,
        "max_lock_age_seconds": 30,
        "quorum_required": False,
    }),
    ("distributed", "shard_aggregation", {
        "integrity_check_enabled": True,
        "max_missing_shards": 0,
        "on_incomplete": "reclaim_and_retry",
    }),

    # ── agent_registry ──
    ("agent_registry", "reload_on_change", True),
    ("agent_registry", "role_assignment", {
        "capability_match_required": True,
        "match_min_score": 0.8,
        "complexity_range_match": True,
        "load_balance_strategy": "least_loaded",
        "no_capability_gap": True,
        "auto_scale_agent_count": True,
        "min_agents_per_role": 1,
        "max_agents_per_role": 10,
    }),
    ("agent_registry", "agents", [
        {
            "name": "qa_agent",
            "type": "lightweight",
            "framework": "agent_factory",
            "tools": ["search", "fetch"],
            "capabilities": ["answer", "summarize"],
            "complexity_range": ["L1", "L2"],
            "enabled": True,
            "max_concurrent_tasks": 5,
        },
        {
            "name": "research_agent",
            "type": "deep",
            "framework": "deepagents",
            "tools": ["search", "fetch", "analyze"],
            "capabilities": ["research", "deep_search", "multi_step"],
            "complexity_range": ["L3", "L4"],
            "enabled": True,
            "max_concurrent_tasks": 3,
        },
    ]),

    # ── pg_pool ──
    ("pg_pool", "min_size", 5),
    ("pg_pool", "max_size", 20),
    ("pg_pool", "connection_timeout_seconds", 10),
    ("pg_pool", "statement_timeout_seconds", 30),
    ("pg_pool", "idle_timeout_seconds", 300),

    # ── backpressure ──
    ("backpressure", "max_queue_size", 1000),
    ("backpressure", "reject_on_overflow", True),
    ("backpressure", "queue_full_status_code", 429),
    ("backpressure", "shed_load_on_memory_percent", 85),

    # ── observability ──
    ("observability", "metrics_exporter", "otel"),
    ("observability", "trace_sample_rate", 0.1),
    ("observability", "slow_query_threshold_ms", 1000),
    ("observability", "health_check_interval_seconds", 10),

    # ── alerting ──
    ("alerting", "enabled", True),
    ("alerting", "channels", ["feishu", "email"]),
    ("alerting", "error_categories", ["tool_failure", "agent_exception", "data_error", "external_dependency"]),
    ("alerting", "root_cause_checkpoint_association", True),
    ("alerting", "consecutive_failures_threshold", 3),
    ("alerting", "slo_breach_rollback", True),

    # ── worker_scaling ──
    ("worker_scaling", "stateless_worker", True),
    ("worker_scaling", "state_backend", "postgres_store"),
    ("worker_scaling", "worker_heartbeat_ttl_seconds", 15),
    ("worker_scaling", "min_workers", 1),
    ("worker_scaling", "max_workers", 16),
    ("worker_scaling", "scale_up_queue_threshold", 50),
    ("worker_scaling", "scale_down_idle_seconds", 300),

    # ── canary ──
    ("canary", "agent_versions", {}),
    ("canary", "config_version", 1),
    ("canary", "rollback_on_error_rate", 0.1),
    ("canary", "config_consistency", {
        "sync_enabled": True,
        "sync_backend": "pg_listen_notify",
        "sync_channel": "orchestrator_config_change",
        "eventual_consistency_check_seconds": 30,
        "max_config_age_seconds": 10,
        "rollback_on_inconsistency": True,
    }),
    ("canary", "config_canary", {
        "enabled": True,
        "mode": "tenant",
        "target_tenants": [],
        "target_percent": 5,
        "metrics_window_minutes": 10,
        "auto_promote_on_success": False,
    }),
    ("canary", "data_isolation", {
        "enabled": True,
        "canary_schema_suffix": "_canary",
        "canary_store_namespace": "canary",
        "canary_checkpoint_prefix": "canary_",
        "no_production_data_leak": True,
    }),

    # ── scale ──
    ("scale", "max_concurrent_tasks", 100),
    ("scale", "max_checkpoint_nodes", 500),
    ("scale", "max_wave_size", 20),
    ("scale", "worker_horizontal_scale", True),
    ("scale", "distributed_lock", "pg_advisory_lock"),
    ("scale", "performance_decay_control", {
        "planning_latency_growth_ratio": 1.3,
        "incremental_planning": True,
        "plan_skeleton_cache_hit_ratio": 0.6,
        "complexity_failure_rate_growth_per_tier": 0.03,
        "adaptive_degradation_on_complexity_upgrade": True,
        "horizontal_scaling_efficiency": 0.85,
        "task_distribution_strategy": "round_robin_with_affinity",
    }),

    # ── multi_tenant ──
    ("multi_tenant", "enabled", True),
    ("multi_tenant", "isolation_level", "schema_rls"),
    ("multi_tenant", "tenant_schema_prefix", "tenant_"),
    ("multi_tenant", "rls_enabled", True),
    ("multi_tenant", "config_isolation", True),
    ("multi_tenant", "rate_limit", {
        "per_tenant_concurrent": 10,
        "per_tenant_qps": 50,
        "per_tenant_token_budget": 100000,
    }),
    ("multi_tenant", "fault_isolation", {
        "tenant_circuit_breaker": True,
        "failure_rate_threshold": 0.5,
        "consecutive_failure_threshold": 5,
        "open_state_duration_seconds": 60,
        "no_cross_tenant_impact": True,
        "tenant_resource_quarantine": True,
    }),

    # ── extensions ──
    ("extensions", "rag", False),
    ("extensions", "multimodal", False),
    ("extensions", "mcp", False),
    ("extensions", "file_pipeline", False),
    ("extensions", "rbac", False),
]


def upgrade() -> None:
    conn = op.get_bind()
    row = conn.execute(text("""
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'unified_runtime_config'
          AND column_name = 'config_key'
        LIMIT 1
    """)).fetchone()
    if row is None:
        # 现行 unified_runtime_config 为单行嵌套 JSONB 结构(无 config_key 列),
        # 本迁移按扁平 config_key 写入的种子不再适用, 由 ConfigDomainLoader
        # 内置默认值兜底, 直接跳过避免写入失败.
        return
    for group, key, value in _CONFIGS:
        json_val = json.dumps(value, ensure_ascii=False)
        conn.execute(
            text(
                "INSERT INTO unified_runtime_config (config_group, config_key, config_value, version, updated_at) "
                "VALUES (:g, :k, CAST(:v AS jsonb), 1, now()) "
                "ON CONFLICT (config_group, config_key) DO NOTHING"
            ),
            {"g": group, "k": key, "v": json_val},
        )


def downgrade() -> None:
    conn = op.get_bind()
    for group, key, _ in _CONFIGS:
        conn.execute(
            text(
                "DELETE FROM unified_runtime_config WHERE config_group = :g AND config_key = :k"
            ),
            {"g": group, "k": key},
        )