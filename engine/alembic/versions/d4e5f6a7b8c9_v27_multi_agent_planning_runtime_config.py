"""v27_multi_agent_planning_runtime_config — 多Agent自主规划运行时默认配置

新增配置组:
  - security: 安全门禁 (启用/高危检测模式/审计留存)
  - tool_execution: 工具执行 (ToolNode/缓存/限流/熔断)
  - model_routing: 多模型路由 (L1-L4 模型选择)
  - plan_memory: 计划记忆 (启用/相似度阈值/缓存)
  - quality_gate: 质量门禁 (六维度阈值)
  - resilience: 弹性 (checkpoint/断点续跑/震荡控制)
"""

import json
from typing import Sequence, Union

from alembic import op
from sqlalchemy.sql import text

# revision identifiers, used by Alembic.
revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, None] = "c3d4e5f6a7b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_RUNTIME_CONFIGS: list[tuple[str, str, dict]] = [
    (
        "security",
        "gate",
        {
            "enabled": True,
            "high_risk_detect": True,
            "pii_masking": True,
            "audit_retention_days": 180,
            "audit_hot_storage_days": 30,
            "audit_hash_chain": True,
        },
    ),
    (
        "tool_execution",
        "defaults",
        {
            "use_tool_node": True,
            "result_cache_ttl": 3600,
            "result_max_chars": 8000,
            "idempotency_ttl": 86400,
            "circuit_breaker_threshold": 5,
            "circuit_breaker_recovery_s": 30,
            "rate_limit_qps": 100,
            "max_parallel": 10,
        },
    ),
    (
        "model_routing",
        "levels",
        {
            "L1": {"model": None, "temperature": 0.1, "fallbacks": []},
            "L2": {"model": None, "temperature": 0.1, "fallbacks": []},
            "L3": {"model": None, "temperature": 0.1, "fallbacks": []},
            "L4": {"model": None, "temperature": 0.1, "fallbacks": []},
        },
    ),
    (
        "plan_memory",
        "defaults",
        {
            "enabled": True,
            "min_similarity": 0.55,
            "reuse_threshold": 0.8,
            "top_k": 3,
            "embed_cache_ttl": 3600,
            "feedback_enabled": True,
        },
    ),
    (
        "quality_gate",
        "thresholds",
        {
            "enabled": True,
            "min_dependency_coverage": 0.95,
            "min_task_count": 1,
            "require_synthesis_task": True,
            "max_error_rate": 0.5,
            "max_iterations": 5,
        },
    ),
    (
        "resilience",
        "defaults",
        {
            "checkpoint_enabled": True,
            "checkpoint_interval_tasks": 3,
            "resume_enabled": True,
            "oscillation_max_rounds": 3,
            "oscillation_improvement_threshold": 1.0,
            "task_heartbeat_ttl_s": 60,
            "task_hard_timeout_s": 1800,
        },
    ),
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
        return
    for group, key, value in _RUNTIME_CONFIGS:
        conn.execute(
            text(
                """
                INSERT INTO unified_runtime_config (config_group, config_key, config_value, version)
                VALUES (:group, :key, cast(:value as jsonb), 1)
                ON CONFLICT (config_group, config_key) DO NOTHING
                """
            ),
            {"group": group, "key": key, "value": json.dumps(value)},
        )


def downgrade() -> None:
    conn = op.get_bind()
    groups = [g for g, _, _ in _RUNTIME_CONFIGS]
    keys = [k for _, k, _ in _RUNTIME_CONFIGS]
    conn.execute(
        text(
            """
            DELETE FROM unified_runtime_config
            WHERE config_group = ANY(:groups)
              AND config_key = ANY(:keys)
            """
        ),
        {"groups": groups, "keys": keys},
    )