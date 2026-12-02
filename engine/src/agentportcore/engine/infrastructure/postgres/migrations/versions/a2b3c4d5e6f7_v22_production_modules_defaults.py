"""Phase 22: 多Agent自主规划生产级模块默认配置.

Revision ID: v22_production_modules_defaults
Revises: v21_multiagent_runtime_defaults
Create Date: 2026-11-06 21:00:00.000000

为 preflight / tool_health / checkpoint_retention / data_retention /
config_canary / resilience 配置组初始化默认 JSONB 值.
所有配置通过 ON CONFLICT DO NOTHING 幂等写入, 不覆盖已有值.
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = "v22_production_modules_defaults"
down_revision = "v21_multiagent_runtime_defaults"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    conn.execute(text("""
        INSERT INTO unified_runtime_config (config_group, config_key, config_value, version) VALUES
            ('preflight', 'enabled', 'true', 1),
            ('preflight', 'plan_simulation', 'true', 1),
            ('preflight', 'tool_health_simulation', 'true', 1),
            ('preflight', 'resource_simulation', 'true', 1),
            ('preflight', 'critical_path_identification', 'true', 1),
            ('preflight', 'auto_correction', 'true', 1),
            ('preflight', 'execution_deviation_threshold', '0.05', 1),
            ('preflight', 'max_concurrent_per_task', '10', 1),
            ('preflight', 'estimated_memory_mb_per_task', '256', 1),
            ('tool_health', 'enabled', 'true', 1),
            ('tool_health', 'check_interval_seconds', '60', 1),
            ('tool_health', 'ping_timeout_seconds', '5', 1),
            ('tool_health', 'unhealthy_threshold_failures', '3', 1),
            ('tool_health', 'healthy_threshold_successes', '1', 1),
            ('tool_health', 'degrade_on_unhealthy', 'true', 1),
            ('checkpoint_retention', 'enabled', 'true', 1),
            ('checkpoint_retention', 'max_age_seconds', '604800', 1),
            ('checkpoint_retention', 'max_count_per_thread', '100', 1),
            ('checkpoint_retention', 'cleanup_interval_seconds', '3600', 1),
            ('data_retention', 'audit_logs',
             '{"enabled": true, "max_age_days": 180, "table": "agentportcore.audit_logs"}', 1),
            ('data_retention', 'event_logs',
             '{"enabled": true, "max_age_days": 90, "table": "agentportcore.event_logs"}', 1),
            ('data_retention', 'plan_memory',
             '{"enabled": true, "max_age_days": 365, "table": "agentportcore.plan_memory"}', 1),
            ('data_retention', 'tool_execution_logs',
             '{"enabled": true, "max_age_days": 30, "table": "agentportcore.tool_execution_logs"}', 1),
            ('config_canary', 'mode', 'off', 1),
            ('config_canary', 'canary_percent', '0', 1),
            ('config_canary', 'error_rate_threshold', '0.1', 1),
            ('config_canary', 'min_samples', '10', 1),
            ('config_canary', 'rollback_cooldown_seconds', '60', 1),
            ('config_canary', 'window_seconds', '300', 1),
            ('resilience', 'failure_prediction',
             '{"enabled": true, "signal_sources": ["tool_health_history", "agent_latency_trend", "data_quality_score", "dependency_status"], "prediction_window_seconds": 30, "high_risk_threshold": 0.7, "prediction_accuracy_min": 0.85}', 1)
        ON CONFLICT (config_group, config_key) DO NOTHING
    """))


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("""
        DELETE FROM unified_runtime_config
        WHERE config_group IN (
            'preflight', 'tool_health', 'checkpoint_retention',
            'data_retention', 'config_canary', 'resilience'
        )
    """))
