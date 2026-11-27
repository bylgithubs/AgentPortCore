from __future__ import annotations

# ── 资源类型 (7.3.2 扩展, 替代 permission_adapter.RESOURCE_TYPES 硬编码) ──
RESOURCE_TYPES: frozenset[str] = frozenset(
    {"tenant", "project", "kb", "agent_instance", "system", "tool", "skill", "sandbox", "mcp", "minio"}
)

SUBJECT_TYPES: frozenset[str] = frozenset({"user", "department", "tenant", "agent"})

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

definition kb {
    relation owner: user | department#inherited_member | tenant#member
    relation member: user | department#inherited_member | tenant#member
    relation viewer: user | department#inherited_member | tenant#member
    relation project: project
    relation tenant: tenant
    permission read = owner + member + viewer + project->read
    permission write = owner + member + project->write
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
    permission manage = owner
}

definition tool {
    relation owner: user | department#inherited_member | tenant#member
    relation member: user | department#inherited_member | tenant#member
    relation project: project
    relation tenant: tenant
    permission invoke = owner + member + project->read
    permission manage = owner
    permission share = owner
}

definition skill {
    relation owner: user | department#inherited_member | tenant#member
    relation member: user | department#inherited_member | tenant#member
    relation project: project
    relation tenant: tenant
    permission invoke = owner + member + project->read
    permission manage = owner
    permission share = owner
}

definition sandbox {
    relation owner: user | department#inherited_member | tenant#member
    relation member: user | department#inherited_member | tenant#member
    relation tenant: tenant
    permission execute = owner + member
    permission manage = owner
}

definition mcp {
    relation owner: user | department#inherited_member | tenant#member
    relation member: user | department#inherited_member | tenant#member
    relation tenant: tenant
    permission invoke = owner + member
    permission manage = owner
}

definition minio {
    relation owner: user | department#inherited_member | tenant#member
    relation member: user | department#inherited_member | tenant#member
    relation viewer: user | department#inherited_member | tenant#member
    relation project: project
    relation tenant: tenant
    permission read = owner + member + viewer + project->read
    permission write = owner + project->write
    permission manage = owner
    permission share = owner
}
"""

# ── OPA Rego 策略 (7.4, ABAC 动态约束; 默认全放行, 由策略叠加约束) ──
OPA_POLICY = """
package agentportcore.authz

default allow = true

allow = false {
    input.action == "sandbox:execute"
    input.subject.risk_level == "high"
}

allow = false {
    input.action == "mcp:write"
    input.subject.mfa_verified != true
    input.resource.classification == "confidential"
}

allow = false {
    input.action == "kb:download"
    input.resource.classification == "restricted"
    input.subject.role != "super_admin"
    input.subject.role != "ops"
}

reason = "abac_high_risk_sandbox" {
    input.action == "sandbox:execute"
    input.subject.risk_level == "high"
}
"""
