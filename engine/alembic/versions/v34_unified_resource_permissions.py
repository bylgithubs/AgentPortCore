"""v34_unified_resource_permissions — ReBAC 统一权限模型.

阶段一: 建 departments + resource_permissions 表, 迁移 knowledge_base_acl 数据
阶段二: 为 projects / knowledge_bases 补 tenant_id (多租户硬隔离)
阶段三: 迁移 agent_config_instances 的 share_* 字段到 resource_permissions, 废弃旧模型
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "v34_unified_resource_permissions"
down_revision: Union[str, None] = "v33_appusers_auth"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = [c["name"] for c in insp.get_columns(table_name)]
    return column_name in cols


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return table_name in insp.get_table_names()


def upgrade() -> None:
    # ── 阶段一: 建表 ──────────────────────────────────────────────
    if not _table_exists("departments"):
        op.create_table(
            "departments",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("tenant_id", sa.String(64), nullable=False),
            sa.Column("name", sa.String(256), nullable=False),
            sa.Column("parent_id", sa.String(64), nullable=True),
            sa.Column("is_deleted", sa.Boolean, nullable=False, server_default=sa.text("false")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.Index("ix_departments_tenant_id", "tenant_id"),
            sa.Index("ix_departments_parent_id", "parent_id"),
            sa.Index("ix_departments_tenant_deleted", "tenant_id", "is_deleted"),
        )

    if not _table_exists("resource_permissions"):
        op.create_table(
            "resource_permissions",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("resource_type", sa.String(32), nullable=False),
            sa.Column("resource_id", sa.String(64), nullable=False),
            sa.Column("subject_type", sa.String(16), nullable=False),
            sa.Column("subject_id", sa.String(64), nullable=False),
            sa.Column("role", sa.String(16), nullable=False, server_default="viewer"),
            sa.Column("tenant_id", sa.String(64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.Index("ix_resource_permissions_resource_type", "resource_type"),
            sa.Index("ix_resource_permissions_resource_id", "resource_id"),
            sa.Index("ix_resource_permissions_subject_type", "subject_type"),
            sa.Index("ix_resource_permissions_subject_id", "subject_id"),
            sa.Index("ix_resource_permissions_tenant_id", "tenant_id"),
            sa.Index(
                "ix_resource_permissions_resource_subject",
                "resource_type", "resource_id", "subject_type", "subject_id",
                unique=True,
            ),
            sa.Index("ix_resource_permissions_subject", "subject_type", "subject_id"),
        )

    # ── 阶段二: 为 projects / knowledge_bases 补 tenant_id ───────
    if not _column_exists("projects", "tenant_id"):
        op.add_column(
            "projects",
            sa.Column("tenant_id", sa.String(64), nullable=False, server_default="global"),
        )
        op.create_index("ix_projects_tenant_id", "projects", ["tenant_id"])

    if not _column_exists("knowledge_bases", "tenant_id"):
        op.add_column(
            "knowledge_bases",
            sa.Column("tenant_id", sa.String(64), nullable=False, server_default="global"),
        )
        op.create_index("ix_knowledge_bases_tenant_id", "knowledge_bases", ["tenant_id"])

    # ── 阶段三: 迁移 knowledge_base_acl 数据 → resource_permissions ──
    if _table_exists("knowledge_base_acl"):
        bind = op.get_bind()
        rows = bind.execute(
            sa.text(
                "SELECT kb_id, uid, role FROM knowledge_base_acl"
            )
        ).fetchall()
        for kb_id, uid, role in rows:
            role_val = role or "viewer"
            bind.execute(
                sa.text(
                    "INSERT INTO resource_permissions "
                    "(id, resource_type, resource_id, subject_type, subject_id, role, tenant_id) "
                    "VALUES (:id, 'kb', :kb_id, 'user', :uid, :role, 'global') "
                    "ON CONFLICT (resource_type, resource_id, subject_type, subject_id) DO NOTHING"
                ),
                {"id": _new_id(), "kb_id": str(kb_id), "uid": str(uid), "role": role_val},
            )

    # ── 阶段三: 迁移 agent_config_instances.share_* → resource_permissions ──
    if _table_exists("agent_config_instances"):
        bind = op.get_bind()
        share_cols = [c for c in ("share_scope", "share_allowed_users_json", "share_allowed_depts_json")
                      if _column_exists("agent_config_instances", c)]
        if share_cols:
            rows = bind.execute(
                sa.text(
                    "SELECT id, tenant_id, share_scope, share_allowed_users_json, share_allowed_depts_json "
                    "FROM agent_config_instances"
                )
            ).fetchall()
            import json

            for inst_id, tenant_id, scope, allowed_users_json, allowed_depts_json in rows:
                tid = tenant_id or "global"
                # owner 权限
                bind.execute(
                    sa.text(
                        "INSERT INTO resource_permissions "
                        "(id, resource_type, resource_id, subject_type, subject_id, role, tenant_id) "
                        "SELECT :id, 'agent_instance', :iid, 'user', owner_user_id, 'owner', :tid "
                        "FROM agent_config_instances WHERE id = :iid "
                        "ON CONFLICT (resource_type, resource_id, subject_type, subject_id) DO NOTHING"
                    ),
                    {"id": _new_id(), "iid": str(inst_id), "tid": tid},
                )
                if scope == "tenant":
                    bind.execute(
                        sa.text(
                            "INSERT INTO resource_permissions "
                            "(id, resource_type, resource_id, subject_type, subject_id, role, tenant_id) "
                            "VALUES (:id, 'agent_instance', :iid, 'tenant', :tid, 'viewer', :tid) "
                            "ON CONFLICT (resource_type, resource_id, subject_type, subject_id) DO NOTHING"
                        ),
                        {"id": _new_id(), "iid": str(inst_id), "tid": tid},
                    )
                elif scope == "department":
                    depts = []
                    if allowed_depts_json:
                        try:
                            depts = json.loads(allowed_depts_json) if isinstance(allowed_depts_json, str) else allowed_depts_json
                        except Exception:
                            depts = []
                    for dept in depts or []:
                        bind.execute(
                            sa.text(
                                "INSERT INTO resource_permissions "
                                "(id, resource_type, resource_id, subject_type, subject_id, role, tenant_id) "
                                "VALUES (:id, 'agent_instance', :iid, 'department', :dept, 'viewer', :tid) "
                                "ON CONFLICT (resource_type, resource_id, subject_type, subject_id) DO NOTHING"
                            ),
                            {"id": _new_id(), "iid": str(inst_id), "dept": str(dept), "tid": tid},
                        )
                if allowed_users_json:
                    users = []
                    try:
                        users = json.loads(allowed_users_json) if isinstance(allowed_users_json, str) else allowed_users_json
                    except Exception:
                        users = []
                    for user in users or []:
                        bind.execute(
                            sa.text(
                                "INSERT INTO resource_permissions "
                                "(id, resource_type, resource_id, subject_type, subject_id, role, tenant_id) "
                                "VALUES (:id, 'agent_instance', :iid, 'user', :uid, 'viewer', :tid) "
                                "ON CONFLICT (resource_type, resource_id, subject_type, subject_id) DO NOTHING"
                            ),
                            {"id": _new_id(), "iid": str(inst_id), "uid": str(user), "tid": tid},
                        )

            # 废弃旧字段
            for col in ("share_scope", "share_allowed_users_json", "share_allowed_depts_json"):
                if _column_exists("agent_config_instances", col):
                    op.drop_column("agent_config_instances", col)


def _new_id() -> str:
    import uuid

    return uuid.uuid4().hex


def downgrade() -> None:
    # 恢复 share 字段
    if not _column_exists("agent_config_instances", "share_scope"):
        op.add_column(
            "agent_config_instances",
            sa.Column("share_scope", sa.String(16), nullable=False, server_default="private"),
        )
    if not _column_exists("agent_config_instances", "share_allowed_users_json"):
        op.add_column(
            "agent_config_instances",
            sa.Column("share_allowed_users_json", sa.JSON, nullable=True),
        )
    if not _column_exists("agent_config_instances", "share_allowed_depts_json"):
        op.add_column(
            "agent_config_instances",
            sa.Column("share_allowed_depts_json", sa.JSON, nullable=True),
        )

    if _column_exists("knowledge_bases", "tenant_id"):
        op.drop_index("ix_knowledge_bases_tenant_id", table_name="knowledge_bases")
        op.drop_column("knowledge_bases", "tenant_id")

    if _column_exists("projects", "tenant_id"):
        op.drop_index("ix_projects_tenant_id", table_name="projects")
        op.drop_column("projects", "tenant_id")

    op.drop_table("resource_permissions")
    op.drop_table("departments")