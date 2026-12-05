"""v49_minio_resource_id_slash — minio resource_id 分隔符由 ":" 改为 "/".

minio 的 resource_id 原约定为 "{bucket}:{prefix}", 但 SpiceDB object_id 的校验正则
`^[a-zA-Z0-9/_|\\-=+]+$` 不允许冒号, 导致 write / check / read 三接口全部返回
HTTP 400, 上传后的 owner 授权从未真正写入 SpiceDB, 列表过滤 fail-close 后为空.
现统一改为 "{bucket}/{prefix}" (S3 bucket 名不含 ":" 与 "/", 首字符即分隔符,
替换可逆). 本迁移将 PG 源表中存量 minio 行的首冒号替换为斜杠, 幂等.

Revision ID: v49_minio_resource_id_slash
Revises: v48_rp_created_at_backfill
Create Date: 2026-12-02
"""
from typing import Sequence, Union

from alembic import op

revision: str = "v49_minio_resource_id_slash"
down_revision: Union[str, None] = "v48_rp_created_at_backfill"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        r"UPDATE resource_permissions "
        r"SET resource_id = regexp_replace(resource_id, '^([^:]+):', '\1/') "
        r"WHERE resource_type = 'minio' AND resource_id LIKE '%:%';"
    )


def downgrade() -> None:
    op.execute(
        r"UPDATE resource_permissions "
        r"SET resource_id = regexp_replace(resource_id, '^([^/]+)/', '\1:') "
        r"WHERE resource_type = 'minio';"
    )