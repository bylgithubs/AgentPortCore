"""v47_swarm_schema_rename — swarm 相关 DB 标识从 *_v20 重命名为 *.

将历史迁移 (v20_swarm_pg / v21_swarm_pg_triggers / v30_swarm_v20_seed_data)
创建的 swarm 配置表、索引、触发器函数与 NOTIFY 频道统一去掉 _v20 后缀，
与运行时代码 (PgRedisRelay 已监听 swarm_config_changed) 及品牌命名保持一致。

重命名映射:
  表:   agent_prompts_v20      -> agent_prompts
        tool_acl_v20            -> tool_acl
        parallel_groups_v20     -> parallel_groups
  索引: idx_parallel_groups_v20_strategy -> idx_parallel_groups_strategy
  函数: swarm_v20_pg_notify_trigger      -> swarm_pg_notify_trigger
  频道: swarm_v20_config_changed         -> swarm_config_changed
  触发器 trg_{table}_notify 随表名重建

Revision ID: v47_swarm_schema_rename
Revises: v46_resource_classification
Create Date: 2026-12-01
"""
from typing import Sequence, Union

from alembic import op

revision: str = "v47_swarm_schema_rename"
down_revision: Union[str, None] = "v46_resource_classification"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

RENAMES: tuple[tuple[str, str], ...] = (
    ("agent_prompts_v20", "agent_prompts"),
    ("tool_acl_v20", "tool_acl"),
    ("parallel_groups_v20", "parallel_groups"),
)


def _drop_triggers(table: str) -> None:
    op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_notify ON {table};")


def _create_triggers(table: str, func: str) -> None:
    op.execute(f"""
        DROP TRIGGER IF EXISTS trg_{table}_notify ON {table};
        CREATE TRIGGER trg_{table}_notify
            AFTER INSERT OR UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION {func}();
    """)


def _rename_table_constraints(old: str, new: str) -> None:
    """将表上所有以 old_ 为前缀的约束名 (pkey / unique key 等) 重命名为 new_ 前缀。

    ALTER TABLE ... RENAME 不会自动重命名主键/唯一约束及其底层索引，
    需显式遍历 pg_constraint 逐个 RENAME CONSTRAINT，保证 *_v20 彻底消失。
    """
    op.execute(f"""
        DO $$
        DECLARE r record;
        BEGIN
            FOR r IN (
                SELECT conname FROM pg_constraint
                WHERE conrelid = '{new}'::regclass
                  AND conname LIKE '{old}_%'
            ) LOOP
                EXECUTE format(
                    'ALTER TABLE {new} RENAME CONSTRAINT %I TO %I',
                    r.conname,
                    replace(r.conname, '{old}_', '{new}_')
                );
            END LOOP;
        END $$;
    """)


def upgrade() -> None:
    # 1. 先移除依赖旧函数的旧触发器，再删旧函数
    for old, _ in RENAMES:
        _drop_triggers(old)
    op.execute("DROP FUNCTION IF EXISTS swarm_v20_pg_notify_trigger();")

    # 2. 重命名索引 (在表 rename 之前或之后均可，索引名独立于表名)
    op.execute(
        "ALTER INDEX IF EXISTS idx_parallel_groups_v20_strategy "
        "RENAME TO idx_parallel_groups_strategy;"
    )

    # 3. 重命名三张表，并重命名表上以旧表名为前缀的约束 (pkey / unique key)
    for old, new in RENAMES:
        op.execute(f"ALTER TABLE IF EXISTS {old} RENAME TO {new};")
        _rename_table_constraints(old, new)

    # 4. 创建新触发器函数 (NOTIFY 新频道，与 PgRedisRelay.PG_CHANNELS 对齐)
    op.execute("""
        CREATE OR REPLACE FUNCTION swarm_pg_notify_trigger()
        RETURNS trigger AS $$
        BEGIN
            PERFORM pg_notify('swarm_config_changed', TG_TABLE_NAME::text);
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
    """)

    # 5. 在新表上重建触发器
    for _, new in RENAMES:
        _create_triggers(new, "swarm_pg_notify_trigger")


def downgrade() -> None:
    # 反向: 移除新触发器/函数 -> 表与索引 rename 回旧名 -> 重建旧函数与触发器
    for old, new in RENAMES:
        _drop_triggers(new)
    op.execute("DROP FUNCTION IF EXISTS swarm_pg_notify_trigger();")

    op.execute(
        "ALTER INDEX IF EXISTS idx_parallel_groups_strategy "
        "RENAME TO idx_parallel_groups_v20_strategy;"
    )
    for old, new in RENAMES:
        op.execute(f"ALTER TABLE IF EXISTS {new} RENAME TO {old};")
        _rename_table_constraints(new, old)

    op.execute("""
        CREATE OR REPLACE FUNCTION swarm_v20_pg_notify_trigger()
        RETURNS trigger AS $$
        BEGIN
            PERFORM pg_notify('swarm_v20_config_changed', TG_TABLE_NAME::text);
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
    """)
    for old, _ in RENAMES:
        _create_triggers(old, "swarm_v20_pg_notify_trigger")