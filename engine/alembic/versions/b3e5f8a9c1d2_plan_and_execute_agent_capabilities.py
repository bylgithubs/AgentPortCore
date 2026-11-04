"""v22_plan_and_execute_agent_capabilities

方案 3 核心表: agent_capabilities (Agent 动态能力注册中心)
PlanAndExecute planner 通过此表获取可用 agent 列表 + 能力匹配

Revision ID: b3e5f8a9c1d2
Revises: 0f6a3b99ce6d
Create Date: 2026-11-04 09:10:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'b3e5f8a9c1d2'
down_revision: Union[str, Sequence[str], None] = '0f6a3b99ce6d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'agent_capabilities',
        sa.Column('id', sa.UUID(as_uuid=True), primary_key=True, server_default=sa.text('gen_random_uuid()')),
        sa.Column('slug', sa.Text, nullable=False, unique=True),
        sa.Column('name', sa.Text, nullable=False),
        sa.Column('description', sa.Text, server_default=''),
        sa.Column('domain', sa.Text, server_default='general'),
        sa.Column('tags', postgresql.ARRAY(sa.Text), server_default=sa.text('ARRAY[]::text[]')),
        sa.Column('tools', postgresql.ARRAY(sa.Text), server_default=sa.text('ARRAY[]::text[]')),
        sa.Column('capabilities', postgresql.JSONB, server_default=sa.text("'{}'::jsonb")),
        sa.Column('max_concurrency', sa.Integer, server_default='10'),
        sa.Column('avg_latency_ms', sa.Float, server_default='0'),
        sa.Column('success_rate', sa.Float, server_default='1.0'),
        sa.Column('load', sa.Float, server_default='0'),
        sa.Column('active', sa.Boolean, server_default=sa.text('true')),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()')),
    )

    op.create_index('ix_agent_capabilities_slug', 'agent_capabilities', ['slug'], unique=True)
    op.create_index('ix_agent_capabilities_active', 'agent_capabilities', ['active'])
    op.create_index('ix_agent_capabilities_domain', 'agent_capabilities', ['domain'])
    op.execute('CREATE INDEX IF NOT EXISTS ix_agent_capabilities_tags_gin ON agent_capabilities USING gin (tags)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_agent_capabilities_tools_gin ON agent_capabilities USING gin (tools)')

    op.execute("""
        INSERT INTO agent_capabilities (slug, name, description, domain, tags, tools, capabilities) VALUES
            ('ChatbotAgent', '通用对话助手', '日常对话、问答、文本处理', 'general', ARRAY['chat', 'qa', 'general'], ARRAY[]::text[], '{"complexity_max": 4, "supports_parallel": true}'),
            ('CodeAgent', '代码工程师', '代码生成、审查、调试、重构', 'engineering', ARRAY['code', 'python', 'typescript', 'debug'], ARRAY['read_file', 'write_file', 'run_command'], '{"complexity_max": 4, "supports_parallel": true}'),
            ('ResearcherAgent', '研究员', '资料搜集、综述、事实核查', 'research', ARRAY['research', 'search', 'summary'], ARRAY['web_search', 'read_webpage'], '{"complexity_max": 3, "supports_parallel": true}'),
            ('PlannerAgent', '规划专家', '复杂问题分解、任务规划', 'coordination', ARRAY['plan', 'decompose', 'orchestrate'], ARRAY[]::text[], '{"complexity_max": 4, "supports_parallel": false}'),
            ('CriticAgent', '批判性评估者', '方案评审、质量把关', 'quality', ARRAY['critic', 'review', 'evaluate'], ARRAY[]::text[], '{"complexity_max": 3, "supports_parallel": true}');
    """)


def downgrade() -> None:
    op.drop_index('ix_agent_capabilities_tools_gin', table_name='agent_capabilities', if_exists=True)
    op.drop_index('ix_agent_capabilities_tags_gin', table_name='agent_capabilities', if_exists=True)
    op.drop_index('ix_agent_capabilities_domain', table_name='agent_capabilities')
    op.drop_index('ix_agent_capabilities_active', table_name='agent_capabilities')
    op.drop_index('ix_agent_capabilities_slug', table_name='agent_capabilities')
    op.drop_table('agent_capabilities')