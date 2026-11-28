from __future__ import annotations

from typing import Any

# ── 资源类型 (7.3.2 扩展, 替代 permission_adapter.RESOURCE_TYPES 硬编码) ──
RESOURCE_TYPES: frozenset[str] = frozenset(
    {"tenant", "project", "kb", "agent_instance", "system", "tool", "skill", "sandbox", "mcp", "minio"}
)

# SpiceDB Schema 中实际定义的资源类型 (7.3.2 / 7.2 分层).
# system 走 RBAC 入口层 (check_system_action 查 users.role + 矩阵), 不写 SpiceDB tuple,
# 故不在 SpiceDB Schema 中声明; purge 遍历 / SpiceDB 读写须用此集合, 避免对未定义类型
# 发起请求触发 HTTP 400 (object definition not found).
SPICEDB_RESOURCE_TYPES: frozenset[str] = frozenset(
    t for t in RESOURCE_TYPES if t != "system"
)

SUBJECT_TYPES: frozenset[str] = frozenset({"user", "department", "tenant", "agent"})

# 领域资源类型 → SpiceDB 对象类型名映射.
# SpiceDB (authzed/spicedb latest) 强制类型名匹配 `[a-z][a-z0-9_]{1,62}[a-z0-9]`, 即 ≥3 字符,
# 领域短名 "kb" 不合法, 故在 SpiceDB 边界统一映射为 "knowledge_base"; 领域代码仍使用 "kb".
SPICEDB_TYPE_MAP: dict[str, str] = {"kb": "knowledge_base"}
_SPICEDB_TYPE_REVERSE: dict[str, str] = {v: k for k, v in SPICEDB_TYPE_MAP.items()}


def to_spicedb_type(name: str) -> str:
    """领域类型 → SpiceDB 类型 (写/查 SpiceDB 时调用)."""
    return SPICEDB_TYPE_MAP.get(name, name)


def from_spicedb_type(name: str) -> str:
    """SpiceDB 类型 → 领域类型 (从 SpiceDB 读回时调用)."""
    return _SPICEDB_TYPE_REVERSE.get(name, name)


# subject_type → SpiceDB subject 必须携带的 optionalRelation (与 SPICEDB_SCHEMA 对齐).
# 资源关系声明为 `user | department#inherited_member | tenant#member`, 故 tenant/department
# 作为 subject 时必须带对应关系, 否则 SpiceDB 拒绝写入 (HTTP 400); user/agent 直接引用不带关系.
_SUBJECT_OPTIONAL_RELATION: dict[str, str] = {
    "tenant": "member",
    "department": "inherited_member",
}


def build_relationship(
    resource_type: str,
    resource_id: str,
    relation: str,
    subject_type: str,
    subject_id: str,
    *,
    subject_relation: str | None = None,
) -> dict[str, Any]:
    """构造 v1 标准关系字典 (外层带 relationship 包裹), subject 自动补 optionalRelation.

    供 full_sync / grant / revoke 等所有写入路径共用, 保证 tenant/department subject
    符合 Schema 声明 (tenant#member / department#inherited_member), 避免写入被拒.
    类型名映射 (kb→knowledge_base) 由 spicedb_client._map_egress 在发往 SpiceDB 前完成.

    subject_relation:
      None → 按 subject_type 自动推断 (tenant→member, department→inherited_member);
      ""   → 显式不带 optionalRelation (如 department#parent 结构边, 其 subject 为裸 department);
      其他 → 强制指定该关系.
    """
    subject: dict[str, Any] = {"object": {"objectType": subject_type, "objectId": str(subject_id)}}
    if subject_relation is None:
        subject_relation = _SUBJECT_OPTIONAL_RELATION.get(subject_type, "")
    if subject_relation:
        subject["optionalRelation"] = subject_relation
    return {
        "relationship": {
            "resource": {"objectType": resource_type, "objectId": str(resource_id)},
            "relation": relation,
            "subject": subject,
        }
    }

# 资源角色 → 动作矩阵 (集中声明, 与 roles.py RESOURCE_ROLE_PERMISSIONS 对齐并扩展)
RESOURCE_ROLE_PERMISSIONS: dict[str, dict[str, frozenset[str]]] = {
    "default": {
        "owner": frozenset({"read", "write", "delete", "share", "manage"}),
        "member": frozenset({"read", "write"}),
        "viewer": frozenset({"read"}),
    },
    "tool": {
        "owner": frozenset({"invoke", "manage", "share"}),
        "member": frozenset({"invoke"}),
        "viewer": frozenset(),
    },
    "skill": {
        "owner": frozenset({"invoke", "manage", "share"}),
        "member": frozenset({"invoke"}),
        "viewer": frozenset(),
    },
    "sandbox": {
        "owner": frozenset({"execute", "manage"}),
        "member": frozenset({"execute"}),
        "viewer": frozenset(),
    },
    "mcp": {
        "owner": frozenset({"invoke", "manage"}),
        "member": frozenset({"invoke"}),
        "viewer": frozenset(),
    },
    "minio": {
        "owner": frozenset({"read", "write", "manage", "share"}),
        "member": frozenset({"read"}),
        "viewer": frozenset(),
    },
}


def role_permissions(resource_type: str, role: str) -> frozenset[str]:
    matrix = RESOURCE_ROLE_PERMISSIONS.get(resource_type) or RESOURCE_ROLE_PERMISSIONS["default"]
    return matrix.get(role or "viewer", frozenset())


# ── SpiceDB Schema (7.3.7, 集中声明资源类型/关系/继承推理) ──
SPICEDB_SCHEMA = """
definition user {}

definition department {
    relation parent: department
    relation member: user
    permission inherited_member = member + parent->inherited_member
}

definition tenant {
    relation owner: user
    relation member: user
    relation viewer: user
    relation department: department
    permission is_member = owner + member + viewer
}

definition project {
    relation owner: user | department#inherited_member | tenant#member
    relation member: user | department#inherited_member | tenant#member
    relation viewer: user | department#inherited_member | tenant#member
    relation tenant: tenant
    permission read = owner + member + viewer
    permission write = owner + member
    permission delete = owner
    permission share = owner
    permission manage = owner
}

definition knowledge_base {
    relation owner: user | department#inherited_member | tenant#member
    relation member: user | department#inherited_member | tenant#member
    relation viewer: user | department#inherited_member | tenant#member
    relation agent: agent_instance
    relation project: project
    relation tenant: tenant
    permission read = owner + member + viewer + project->read + agent
    permission write = owner + member + project->write + agent
    permission delete = owner + project->delete
    permission share = owner + project->share
    permission manage = owner + project->manage
}

definition agent_instance {
    relation owner: user | department#inherited_member | tenant#member
    relation member: user | department#inherited_member | tenant#member
    relation viewer: user | department#inherited_member | tenant#member
    relation invoker: user
    relation bound_tool: tool
    relation bound_skill: skill
    relation tenant: tenant
    permission read = owner + member + viewer
    permission write = owner + member
    permission invoke = owner + member + invoker
    permission use_tool = invoke + bound_tool->invoke
    permission use_skill = invoke + bound_skill->invoke
    permission delete = owner
    permission share = owner
    permission manage = owner
}

definition tool {
    relation owner: user | department#inherited_member | tenant#member
    relation member: user | department#inherited_member | tenant#member
    relation agent: agent_instance
    relation project: project
    relation tenant: tenant
    permission invoke = owner + member + project->read + agent
    permission manage = owner
    permission share = owner
}

definition skill {
    relation owner: user | department#inherited_member | tenant#member
    relation member: user | department#inherited_member | tenant#member
    relation agent: agent_instance
    relation project: project
    relation tenant: tenant
    permission invoke = owner + member + project->read + agent
    permission manage = owner
    permission share = owner
}

definition sandbox {
    relation owner: user | department#inherited_member | tenant#member
    relation member: user | department#inherited_member | tenant#member
    relation agent: agent_instance
    relation tenant: tenant
    permission execute = owner + member + agent
    permission manage = owner
}

definition mcp {
    relation owner: user | department#inherited_member | tenant#member
    relation member: user | department#inherited_member | tenant#member
    relation agent: agent_instance
    relation tenant: tenant
    permission invoke = owner + member + agent
    permission manage = owner
}

definition minio {
    relation owner: user | department#inherited_member | tenant#member
    relation member: user | department#inherited_member | tenant#member
    relation viewer: user | department#inherited_member | tenant#member
    relation agent: agent_instance
    relation project: project
    relation tenant: tenant
    permission read = owner + member + viewer + project->read + agent
    permission write = owner + project->write + agent
    permission manage = owner
    permission share = owner
}
"""

# ── OPA Rego 策略 (7.4, ABAC 动态约束; 默认全放行, 由策略叠加约束) ──
# 使用 rego.v1 语法: OPA 1.x 默认 rego.v1, 规则体必须带 `if` 关键字, 声明赋值用 `:=`
OPA_POLICY = """
package agentportcore.authz

import rego.v1

default allow := true

allow := false if {
    input.action == "sandbox:execute"
    input.subject.risk_level == "high"
}

allow := false if {
    input.action == "mcp:write"
    input.subject.mfa_verified != true
    input.resource.classification == "confidential"
}

allow := false if {
    input.action == "kb:download"
    input.resource.classification == "restricted"
    input.subject.role != "super_admin"
    input.subject.role != "ops"
}

reason := "abac_high_risk_sandbox" if {
    input.action == "sandbox:execute"
    input.subject.risk_level == "high"
}
"""