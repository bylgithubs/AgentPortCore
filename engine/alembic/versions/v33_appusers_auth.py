"""v33_appusers_auth — 为 users 表添加认证与多租户字段.

为已有的 users 表添加认证与多租户相关字段:
- tenant_id: 租户标识（多租户隔离）
- email: 用户邮箱（登录凭证）
- password_hash: Argon2id 密码哈希
- role: 用户角色
- is_active: 账号是否启用
- updated_at: 更新时间
- last_login_at: 最后登录时间

并添加 (tenant_id, email)、(tenant_id, username) 唯一约束。
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from idempotent import column_exists, constraint_exists, index_exists


revision: str = "v33_appusers_auth"
down_revision: Union[str, None] = "v32_plan_memory_plan_json"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    if not column_exists(conn, "users", "tenant_id"):
        op.add_column("users", sa.Column("tenant_id", sa.String(64), nullable=False, server_default="global"))
    if not column_exists(conn, "users", "email"):
        op.add_column("users", sa.Column("email", sa.String(256), nullable=True))
    if not column_exists(conn, "users", "password_hash"):
        op.add_column("users", sa.Column("password_hash", sa.String(256), nullable=True))
    if not column_exists(conn, "users", "role"):
        op.add_column("users", sa.Column("role", sa.String(32), nullable=False, server_default="member"))
    if not column_exists(conn, "users", "is_active"):
        op.add_column("users", sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")))
    if not column_exists(conn, "users", "updated_at"):
        op.add_column("users", sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")))
    if not column_exists(conn, "users", "last_login_at"):
        op.add_column("users", sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True))

    if not index_exists(conn, "ix_users_tenant_id"):
        op.create_index("ix_users_tenant_id", "users", ["tenant_id"])
    if not index_exists(conn, "ix_users_email"):
        op.create_index("ix_users_email", "users", ["email"])
    if not constraint_exists(conn, "users", "uq_users_tenant_email"):
        op.create_unique_constraint("uq_users_tenant_email", "users", ["tenant_id", "email"])
    if not constraint_exists(conn, "users", "uq_users_tenant_username"):
        op.create_unique_constraint("uq_users_tenant_username", "users", ["tenant_id", "username"])


def downgrade() -> None:
    op.drop_constraint("uq_users_tenant_username", "users", type_="unique")
    op.drop_constraint("uq_users_tenant_email", "users", type_="unique")
    op.drop_index("ix_users_email", table_name="users")
    op.drop_index("ix_users_tenant_id", table_name="users")

    op.drop_column("users", "last_login_at")
    op.drop_column("users", "updated_at")
    op.drop_column("users", "is_active")
    op.drop_column("users", "role")
    op.drop_column("users", "password_hash")
    op.drop_column("users", "email")
    op.drop_column("users", "tenant_id")