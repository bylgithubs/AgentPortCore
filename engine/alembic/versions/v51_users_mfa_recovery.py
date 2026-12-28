"""v51_users_mfa_recovery — users 表新增 MFA 恢复码字段.

7.8.1 MFA 安全补齐:
- mfa_recovery_codes: 加密后的恢复码列表 (JSON 字符串经 SecretManager Fernet 加密),
  用于手机丢失 / TOTP 设备不可用时的兜底登录, 单码一次性消费.

幂等: 列已存在则跳过, 兼容 create_all 已建表的环境.

Revision ID: v51_users_mfa_recovery
Revises: v50_conversation_pinned
Create Date: 2026-12-04
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from idempotent import column_exists

revision: str = "v51_users_mfa_recovery"
down_revision: Union[str, None] = "v50_conversation_pinned"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    if not column_exists(conn, "users", "mfa_recovery_codes"):
        op.add_column("users", sa.Column("mfa_recovery_codes", sa.Text(), nullable=True))


def downgrade() -> None:
    conn = op.get_bind()
    if column_exists(conn, "users", "mfa_recovery_codes"):
        op.drop_column("users", "mfa_recovery_codes")