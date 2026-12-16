"""Alembic 迁移共享的幂等 DDL 存在性检查辅助.

背景:
  链根 ``bootstrap_orm_base`` 已通过 ``Base.metadata.create_all`` 建出全部
  ORM 表(最新结构). 后续历史增量迁移中的 ``op.add_column`` /
  ``op.create_index`` / ``op.create_table`` / ``op.create_unique_constraint``
  可能因对象已存在而失败 (DuplicateColumn / DuplicateTable / DuplicateObject).

  本模块提供基于 ``information_schema`` / ``pg_indexes`` 的存在性判断,
  供迁移在执行 DDL 前调用, 使迁移链在"表已由 create_all 建好"的空库上
  也能幂等执行, 同时不影响对象尚不存在的传统增量场景.
"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Connection


def column_exists(conn: Connection, table: str, column: str) -> bool:
    return (
        conn.execute(
            text("""
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = :t AND column_name = :c
                LIMIT 1
            """),
            {"t": table, "c": column},
        ).fetchone()
        is not None
    )


def table_exists(conn: Connection, table: str) -> bool:
    return (
        conn.execute(
            text("""
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = current_schema() AND table_name = :t
                LIMIT 1
            """),
            {"t": table},
        ).fetchone()
        is not None
    )


def index_exists(conn: Connection, name: str) -> bool:
    return (
        conn.execute(
            text("""
                SELECT 1 FROM pg_indexes
                WHERE schemaname = current_schema() AND indexname = :n
                LIMIT 1
            """),
            {"n": name},
        ).fetchone()
        is not None
    )


def constraint_exists(conn: Connection, table: str, name: str) -> bool:
    return (
        conn.execute(
            text("""
                SELECT 1 FROM information_schema.table_constraints
                WHERE table_schema = current_schema()
                  AND table_name = :t AND constraint_name = :n
                LIMIT 1
            """),
            {"t": table, "n": name},
        ).fetchone()
        is not None
    )