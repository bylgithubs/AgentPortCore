"""bootstrap_orm_base — 以 ORM 模型为 schema 真相的自举基线.

Revision ID: bootstrap_orm_base
Revises:
Create Date: 2026-11-05 00:00:00.000000

设计说明:
  Alembic 主链历史上是"增量迁移"模型 —— 基线 7a2086e8e70d 为空占位(pass),
  核心业务表(users / conversations / unified_config 等)从未在迁移链中建表,
  完全依赖应用启动时 Base.metadata.create_all 兜底. 这导致在干净空库上
  单独执行 `alembic upgrade head` 会因表不存在而失败(首个失败点 v33 依赖 users 表).

  本迁移作为新链根, 在最前面用 ORM 元数据一次性建出全部表(含正确的
  单行嵌套 JSONB 结构 unified_config / unified_runtime_config), 使迁移链
  在空库上也能自举执行; 同时保持幂等(表已存在则跳过), 不影响已 stamp 到
  head 的现有库.

  unified_config 的行结构以 ORM 模型为准(单行嵌套 JSONB, config_group 主键),
  后续 v20 / v31 等历史迁移对旧"多行"结构的建表/插种/旧触发器操作均会在
  检测到单行结构后跳过, 由 database.py 的 _ensure_config_change_triggers
  与 ConfigDomainLoader 内置默认值共同兜底.

  downgrade 为 no-op: 不执行全表 DROP, 避免误删已 stamp 到 head 的生产数据.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "bootstrap_orm_base"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
    conn.execute(text("CREATE SCHEMA IF NOT EXISTS agentportcore"))
    conn.execute(text("SET search_path TO agentportcore, public"))

    from agentportcore.engine.infrastructure.postgres.database import Base

    import agentportcore.engine.infrastructure.postgres.models  # noqa: F401  注册全部 ORM 模型到 Base.metadata

    Base.metadata.create_all(conn, checkfirst=True)


def downgrade() -> None:
    pass