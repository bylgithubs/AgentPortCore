"""v42_users_auth_fields — users 表新增 7.8 认证补齐字段.

阶段三 (7.8):
- mfa_secret / mfa_enabled: TOTP MFA (7.8.2)
- sso_identity (JSONB): 企业 IdP 身份 (7.8.1)
- passkey_credentials (JSONB): Passkey/WebAuthn 公钥凭证 (7.8.7)

幂等: 列已存在则跳过, 兼容 create_all 已建表的环境.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "v42_users_auth_fields"
down_revision: Union[str, None] = "v41_kb_owner_backfill"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return table_name in insp.get_table_names()


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = [c["name"] for c in insp.get_columns(table_name)]
    return column_name in cols


def upgrade() -> None:
    if not _table_exists("users"):
        return
    with op.batch_alter_table("users") as batch:
        if not _column_exists("users", "mfa_secret"):
            batch.add_column(sa.Column("mfa_secret", sa.Text(), nullable=True))
        if not _column_exists("users", "mfa_enabled"):
            batch.add_column(sa.Column("mfa_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")))
        if not _column_exists("users", "sso_identity"):
            batch.add_column(sa.Column("sso_identity", JSONB(), nullable=True))
        if not _column_exists("users", "passkey_credentials"):
            batch.add_column(sa.Column("passkey_credentials", JSONB(), nullable=True))


def downgrade() -> None:
    if not _table_exists("users"):
        return
    with op.batch_alter_table("users") as batch:
        for col in ("passkey_credentials", "sso_identity", "mfa_enabled", "mfa_secret"):
            if _column_exists("users", col):
                batch.drop_column(col)
