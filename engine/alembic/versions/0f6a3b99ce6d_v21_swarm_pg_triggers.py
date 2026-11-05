"""v21_swarm_pg_triggers — PG trigger 自动 pg_notify 热重载.

三张表 (parallel_groups_v20 / agent_prompts_v20 / tool_acl_v20) 的 INSERT/UPDATE/DELETE
自动触发 pg_notify('swarm_v20_config_changed', table_name::text)
→ PgRedisRelay LISTEN → Redis Pub/Sub → ConfigDomainLoaderV5 L1 缓存失效 (实施方案 5.2).

Revision ID: 0f6a3b99ce6d
Revises: v20_swarm_pg
Create Date: 2026-11-03 19:05:53.212675
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0f6a3b99ce6d'
down_revision: Union[str, Sequence[str], None] = 'v20_swarm_pg'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION swarm_v20_pg_notify_trigger()
        RETURNS trigger AS $$
        BEGIN
            PERFORM pg_notify('swarm_v20_config_changed', TG_TABLE_NAME::text);
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
    """)

    for table in ('parallel_groups_v20', 'agent_prompts_v20', 'tool_acl_v20'):
        op.execute(f"""
            DROP TRIGGER IF EXISTS trg_{table}_notify ON {table};
            CREATE TRIGGER trg_{table}_notify
                AFTER INSERT OR UPDATE OR DELETE ON {table}
                FOR EACH ROW EXECUTE FUNCTION swarm_v20_pg_notify_trigger();
        """)


def downgrade() -> None:
    for table in ('parallel_groups_v20', 'agent_prompts_v20', 'tool_acl_v20'):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_notify ON {table};")
    op.execute("DROP FUNCTION IF EXISTS swarm_v20_pg_notify_trigger();")