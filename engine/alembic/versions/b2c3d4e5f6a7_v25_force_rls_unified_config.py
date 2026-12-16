"""Phase 25: RLS 强制生效 + unified_config 多租户隔离.

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-11-06 12:00:00.000000

生产安全加固:
  1. 对所有已启用 RLS 的表添加 FORCE ROW LEVEL SECURITY
     - 默认情况下表 owner 绕过 RLS，FORCE 后 owner 也受策略约束
     - 配合应用连接层 SET app.tenant_id 实现真正的租户隔离
  2. 对 unified_config 启用 RLS + tenant_isolation 策略（该表已有 tenant_id 列）
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = "b2c3d4e5f6a7"
down_revision = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None


RLS_TABLES = [
    "plan_memory_v20",
    "plan_feedback_v20",
    "skill_usage_v20",
    "agent_template_v20",
    "skills_config_v20",
    "plan_memory_archive_v20",
    "audit_log",
    "task_progress",
    "tool_result_index",
]


def upgrade() -> None:
    conn = op.get_bind()

    for table in RLS_TABLES:
        conn.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        conn.execute(text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))

    # unified_config 现行结构为单行嵌套 JSONB(config_group 主键, 无 tenant_id 列),
    # 仅在表仍含 tenant_id 列(旧多行结构)时才建立基于 tenant_id 的 RLS 策略;
    # 单行结构下跳过, 避免无对应策略的 FORCE RLS 阻断运行时读写.
    has_tenant_col = conn.execute(text("""
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'unified_config'
          AND column_name = 'tenant_id'
        LIMIT 1
    """)).fetchone()
    if has_tenant_col is not None:
        conn.execute(text("ALTER TABLE unified_config ENABLE ROW LEVEL SECURITY"))
        conn.execute(text("ALTER TABLE unified_config FORCE ROW LEVEL SECURITY"))
        conn.execute(text("DROP POLICY IF EXISTS tenant_isolation ON unified_config"))
        conn.execute(text("""
            CREATE POLICY tenant_isolation ON unified_config
                USING (tenant_id = current_setting('app.tenant_id', true) OR tenant_id = 'global')
                WITH CHECK (tenant_id = current_setting('app.tenant_id', true) OR tenant_id = 'global')
        """))


def downgrade() -> None:
    conn = op.get_bind()

    conn.execute(text("DROP POLICY IF EXISTS tenant_isolation ON unified_config"))
    conn.execute(text("ALTER TABLE unified_config NO FORCE ROW LEVEL SECURITY"))
    conn.execute(text("ALTER TABLE unified_config DISABLE ROW LEVEL SECURITY"))

    for table in RLS_TABLES:
        conn.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))