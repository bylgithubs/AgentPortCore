"""v20_swarm_parallel_groups

Revision ID: v20_swarm_pg
Revises: 7a2086e8e70d
Create Date: 2026-11-03 17:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID, JSONB


revision: str = 'v20_swarm_pg'
down_revision: Union[str, Sequence[str], None] = '7a2086e8e70d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"')

    op.create_table(
        'parallel_groups_v20',
        sa.Column('id', UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('name', sa.VARCHAR(128), nullable=False),
        sa.Column('description', sa.TEXT(), nullable=True),
        sa.Column('strategy', sa.VARCHAR(32), nullable=False, server_default='all_parallel'),
        sa.Column('agent_slugs', JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('tool_acl', JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('enabled', sa.BOOLEAN(), nullable=False, server_default=sa.true()),
        sa.Column('priority', sa.INTEGER(), nullable=False, server_default='100'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        'idx_parallel_groups_v20_strategy',
        'parallel_groups_v20',
        ['strategy'],
        postgresql_where=sa.text('enabled = TRUE'),
    )

    op.create_table(
        'agent_prompts_v20',
        sa.Column('id', UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('agent_slug', sa.VARCHAR(64), nullable=False, unique=True),
        sa.Column('system_prompt', sa.TEXT(), nullable=True),
        sa.Column('swarm_enabled', sa.BOOLEAN(), nullable=False, server_default=sa.true()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        'tool_acl_v20',
        sa.Column('id', UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('agent_slug', sa.VARCHAR(64), nullable=False, unique=True),
        sa.Column('block_tools', JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('allow_tools', JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_index('idx_parallel_groups_v20_strategy', table_name='parallel_groups_v20', if_exists=True)
    op.drop_table('parallel_groups_v20', if_exists=True)
    op.drop_table('agent_prompts_v20', if_exists=True)
    op.drop_table('tool_acl_v20', if_exists=True)