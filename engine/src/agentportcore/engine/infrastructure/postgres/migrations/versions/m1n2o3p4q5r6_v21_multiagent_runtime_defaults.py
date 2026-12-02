"""Phase 21: 多Agent自主规划运行时默认配置.

Revision ID: v21_multiagent_runtime_defaults
Revises: v20_planmemory_unified_config
Create Date: 2026-11-06 10:00:00.000000

实施方案配置外置 — 为 security / tool_execution / plan_memory /
model_routing / quality_gate / planning 配置组初始化默认 JSONB 值.
所有配置通过 ON CONFLICT DO NOTHING 幂等写入, 不覆盖已有值.
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = "v21_multiagent_runtime_defaults"
down_revision = "v20_planmemory_unified_config"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    conn.execute(text("""
        INSERT INTO unified_runtime_config (config_group, config_key, config_value, version) VALUES
            ('security', 'high_risk_actions',
             '["delete", "drop", "remove", "truncate", "grant", "revoke", "modify", "alter", "change", "copy", "exfiltrate", "dump", "shutdown", "reboot", "restart"]', 1),
            ('security', 'pii_patterns',
             '{"phone": "\\\\b1[3-9]\\\\d{9}\\\\b", "id_card": "\\\\b\\\\d{17}[\\\\dXx]\\\\b", "email": "\\\\b[\\\\w.+-]+@[\\\\w-]+\\\\.[\\\\w.-]+\\\\b", "ip": "\\\\b(?:\\\\d{1,3}\\\\.){3}\\\\d{1,3}\\\\b", "api_key": "(?i)sk-[A-Za-z0-9]{16,}", "bank_card": "\\\\b\\\\d{16,19}\\\\b", "password": "(?i)(password|passwd|pwd|secret|token)[\\'\"\\\\s:=]+[\\'\"][^\\'\"]{3,}[\\'\"]"}', 1),
            ('tool_execution', 'result_max_chars', '8000', 1),
            ('tool_execution', 'large_result_threshold_bytes', '1048576', 1),
            ('tool_execution', 'max_concurrent', '10', 1),
            ('tool_execution', 'pii_sanitization', 'true', 1),
            ('tool_execution', 'retry',
             '{"max_attempts": 3, "base_delay_seconds": 1, "max_delay_seconds": 30, "jitter": true}', 1),
            ('tool_execution', 'rate_limit',
             '{"enabled": true, "default_qps": 10}', 1),
            ('tool_execution', 'circuit_breaker',
             '{"failure_threshold": 5, "cool_down_seconds": 60}', 1),
            ('plan_memory', 'reuse_threshold', '0.85', 1),
            ('plan_memory', 'candidate_limit', '50', 1),
            ('plan_memory', 'min_similarity', '0.55', 1),
            ('plan_memory', 'top_k', '5', 1),
            ('plan_memory', 'embedding_cache',
             '{"enabled": true, "ttl_seconds": 3600}', 1),
            ('model_routing', 'default_model',
             '{"provider": "qwen", "model": "qwen-max"}', 1),
            ('model_routing', 'fallback_model',
             '{"provider": "openai", "model": "gpt-4o"}', 1),
            ('model_routing', 'allowed_providers',
             '["qwen", "openai", "anthropic", "deepseek", "gemini"]', 1),
            ('quality_gate', 'enabled', 'true', 1),
            ('quality_gate', 'min_synthesis_score', '0.6', 1),
            ('quality_gate', 'max_error_rate', '0.3', 1),
            ('quality_gate', 'require_synthesis_task', 'true', 1),
            ('quality_gate', 'check_all_dependencies', 'true', 1),
            ('quality_gate', 'enforce_agent_compat', 'true', 1),
            ('planning', 'max_iterations', '8', 1),
            ('planning', 'max_parallel_tasks', '10', 1),
            ('planning', 'no_improvement_limit', '3', 1),
            ('planning', 'min_score_threshold', '0.6', 1)
        ON CONFLICT (config_group, config_key) DO NOTHING
    """))


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("""
        DELETE FROM unified_runtime_config
        WHERE config_group IN (
            'security', 'tool_execution', 'plan_memory',
            'model_routing', 'quality_gate', 'planning'
        )
    """))
