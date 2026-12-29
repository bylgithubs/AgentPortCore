from __future__ import annotations

from agentportcore.engine.infrastructure.postgres.database import Base, utc_now
from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR


class AppUser(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    uid = Column(String(64), unique=True, index=True, nullable=False)
    tenant_id = Column(String(64), index=True, nullable=False, default="global", server_default="global")
    username = Column(String(128), nullable=False)
    email = Column(String(256), nullable=True, index=True)
    phone = Column(String(32), nullable=True, index=True)
    password_hash = Column(String(256), nullable=True)
    role = Column(String(32), nullable=False, default="member", server_default="member")
    app_id = Column(String(64), nullable=True, index=True)
    is_active = Column(Boolean, default=True, nullable=False, server_default="true")
    is_deleted = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)
    last_login_at = Column(DateTime(timezone=True), nullable=True)
    # 7.8.1 MFA (TOTP): mfa_secret 经 SecretManager Fernet 加密后落盘, mfa_enabled 表示已激活
    mfa_secret = Column(Text, nullable=True)
    mfa_enabled = Column(Boolean, default=False, nullable=False, server_default="false")
    # 7.8.1 MFA 恢复码: 加密后的 JSON 列表 (单码一次性消费), 手机丢失时兜底登录
    mfa_recovery_codes = Column(Text, nullable=True)
    # 7.8.1 SSO: 企业 IdP 身份 {provider, sub, email, name}, 同一 provider+sub 唯一对应用户
    sso_identity = Column(JSONB, nullable=True)
    # 7.8.7 Passkey/WebAuthn: 公钥凭证列表 [{credential_id, public_key, sign_count, transports}]
    passkey_credentials = Column(JSONB, nullable=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "email", name="uq_users_tenant_email"),
        UniqueConstraint("tenant_id", "username", name="uq_users_tenant_username"),
        UniqueConstraint("tenant_id", "phone", name="uq_users_tenant_phone"),
    )


class Project(Base):
    __tablename__ = "projects"

    id = Column(Integer, primary_key=True, autoincrement=True)
    uid = Column(String(64), index=True, nullable=False)
    tenant_id = Column(String(64), index=True, nullable=False, default="global", server_default="global")
    name = Column(String(256), nullable=False)
    description = Column(Text, nullable=True)
    classification = Column(String(32), nullable=False, default="internal", server_default="internal")
    is_deleted = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (Index("ix_projects_uid_deleted", "uid", "is_deleted"),)


class Conversation(Base):
    __tablename__ = "conversations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_thread_id = Column(String(64), unique=True, index=True, nullable=False)
    uid = Column(String(64), index=True, nullable=False)
    project_id = Column(Integer, index=True, nullable=False)
    title = Column(String(512), nullable=True)
    is_deleted = Column(Boolean, default=False, nullable=False)

    summary = Column(Text, nullable=True, comment="会话全局摘要（摘要树根节点）")
    summary_version = Column(Integer, default=0, nullable=False)
    summary_updated_at = Column(DateTime(timezone=True), nullable=True)
    is_archived = Column(Boolean, default=False, nullable=False, index=True)
    archived_at = Column(DateTime(timezone=True), nullable=True)

    is_pinned = Column(Boolean, default=False, nullable=False, index=True)
    pinned_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


TERMINAL_RUN_STATUSES = frozenset({"completed", "failed", "cancelled", "interrupted"})

RUN_STATUS_CHOICES = (
    "queued",
    "running",
    "completed",
    "failed",
    "cancelled",
    "interrupted",
)


class AgentRun(Base):
    """Run生命周期模型（方案12：单表 + JSONB 执行历史，避免多表 JOIN）。"""

    __tablename__ = "agent_runs"

    id = Column(String(64), primary_key=True)
    conversation_thread_id = Column(String(64), index=True, nullable=False)
    uid = Column(String(64), index=True, nullable=False)
    agent_slug = Column(String(64), index=True, nullable=False)
    instance_id = Column(
        String(64), index=True, nullable=True,
        comment="AgentConfigInstance ID — Run 通过哪个实例创建，可追溯到用户级配置覆盖",
    )
    project_id = Column(Integer, index=True, nullable=True)

    status = Column(String(32), default="queued", index=True, nullable=False)
    run_type = Column(
        String(32),
        default="chat",
        nullable=False,
        comment="Run type: chat|agent_run|dag_session|subagent_run|replica_run|handoff_run|planner_run|sandbox_run",
    )
    runtime_scope_id = Column(String(64), nullable=True, index=True)

    created_by_run_id = Column(String(64), nullable=True, index=True)
    parent_thread_id = Column(String(64), nullable=True, index=True)

    owner_worker_id = Column(String(128), nullable=True)
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    cancel_requested = Column(Boolean, default=False, nullable=False)

    input_payload = Column(JSONB, default=dict, nullable=False)
    owner_info = Column(JSONB, default=dict, nullable=False)
    execution_history = Column(JSONB, default=list, nullable=False)
    execution_tree = Column(JSONB, default=dict, nullable=False)

    manifest = Column(JSONB, default=dict, nullable=False)
    manifest_fingerprint = Column(String(64), nullable=True)

    plan_type = Column(String(32), nullable=True)
    plan_data = Column(JSONB, default=dict, nullable=False)

    checkpoint_thread_id = Column(String(64), nullable=True)

    token_usage = Column(JSONB, default=dict, nullable=False)
    error_type = Column(String(64), nullable=True)
    error_message = Column(Text, nullable=True)

    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    __table_args__ = (
        Index("ix_agent_runs_status_uid", "status", "uid"),
        Index("ix_agent_runs_thread_type", "conversation_thread_id", "run_type"),
    )


class Message(Base):
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_thread_id = Column(String(64), index=True, nullable=False)
    role = Column(String(32), nullable=False)
    content = Column(Text, nullable=False)
    content_blocks = Column(JSONB, default=list, nullable=True)
    extra_metadata = Column(JSONB, default=dict, nullable=False)
    embedding = Column(Vector(1024), nullable=True, comment="消息正文向量化")
    content_tsv = Column(TSVECTOR, nullable=True, comment="PG全文检索向量，用于BM25")
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (
        Index("ix_messages_tsv", "content_tsv", postgresql_using="gin"),
    )


class KnowledgeBase(Base):
    __tablename__ = "knowledge_bases"

    id = Column(String(64), primary_key=True)
    uid = Column(String(64), index=True, nullable=False)
    tenant_id = Column(String(64), index=True, nullable=False, default="global", server_default="global")
    project_id = Column(Integer, index=True, nullable=True)

    name = Column(String(256), nullable=False)
    description = Column(Text, nullable=True)
    classification = Column(String(32), nullable=False, default="internal", server_default="internal")

    chunk_size = Column(Integer, default=512)
    chunk_overlap = Column(Integer, default=64)
    chunking_strategy = Column(String(32), default="recursive")

    embedding_model = Column(String(128), default="text-embedding-3-small")
    embedding_dim = Column(Integer, default=1536)
    embedding_backends = Column(JSONB, nullable=True)
    multi_backend_rrf_k = Column(Integer, nullable=True, default=60)

    retrieval_strategy = Column(String(32), default="hybrid_rerank")
    reranker_enabled = Column(Boolean, default=False)
    reranker_model = Column(String(128), default="bge-reranker-v2-m3")
    bm25_weight = Column(Float, default=0.4)
    vector_weight = Column(Float, default=0.6)
    rrf_k = Column(Integer, default=60)

    max_chunks = Column(Integer, nullable=True)
    chunk_count = Column(Integer, default=0, nullable=False)
    file_count = Column(Integer, default=0, nullable=False)

    extra_metadata = Column(JSONB, default=dict, nullable=False)
    is_deleted = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("ix_knowledge_bases_uid_deleted", "uid", "is_deleted"),
        Index("ix_knowledge_bases_embedding", "embedding_model"),
    )


class KnowledgeFile(Base):
    __tablename__ = "knowledge_files"

    id = Column(String(64), primary_key=True)
    kb_id = Column(String(64), index=True, nullable=False)
    uid = Column(String(64), index=True, nullable=False)

    filename = Column(String(512), nullable=False)
    source_path = Column(String(1024), nullable=True)
    content_type = Column(String(64), nullable=False, default="text")
    mime_type = Column(String(128), nullable=True)
    thumbnail_url = Column(String(1024), nullable=True)

    status = Column(String(32), default="uploaded", index=True)
    content_hash = Column(String(64), nullable=True)
    file_size = Column(Integer, nullable=True)
    chunk_count = Column(Integer, default=0)
    token_count = Column(Integer, default=0)

    parser_config = Column(JSONB, default=dict, nullable=False)
    error_message = Column(Text, nullable=True)

    parent_id = Column(String(64), nullable=True, index=True)
    is_folder = Column(Boolean, default=False, nullable=False)

    version = Column(Integer, default=1, nullable=False)
    graph_built = Column(Boolean, default=False, nullable=False)

    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("ix_knowledge_files_kb_status", "kb_id", "status"),
        Index("ix_knowledge_files_kb_parent", "kb_id", "parent_id", "is_folder"),
        Index("ix_knowledge_files_kb_hash", "kb_id", "content_hash"),
    )


class KnowledgeFileVersion(Base):
    __tablename__ = "knowledge_file_versions"

    id = Column(String(64), primary_key=True)
    file_id = Column(String(64), index=True, nullable=False)
    kb_id = Column(String(64), index=True, nullable=False)
    uid = Column(String(64), index=True, nullable=False)
    version = Column(Integer, nullable=False)

    content_hash = Column(String(64), nullable=True)
    file_size = Column(Integer, nullable=True)
    chunk_count = Column(Integer, nullable=True)
    status = Column(String(32), nullable=True)
    snapshot = Column(JSONB, default=dict, nullable=False)

    created_at = Column(DateTime(timezone=True), default=utc_now)

    __table_args__ = (Index("ix_knowledge_file_versions_file", "file_id", "version"),)


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"

    id = Column(String(64), primary_key=True)
    kb_id = Column(String(64), index=True, nullable=False)
    uid = Column(String(64), index=True, nullable=False)

    file_id = Column(String(64), index=True, nullable=True)
    parent_chunk_id = Column(String(64), index=True, nullable=True)
    chunk_index = Column(Integer, nullable=True)

    content = Column(Text, nullable=False)

    embedding = Column(Vector(1024), nullable=True)

    token_count = Column(Integer, default=0, nullable=False)
    extra_metadata = Column(JSONB, default=dict, nullable=False)
    embedding_model = Column(String(128), nullable=True)
    embedding_version = Column(Integer, default=1, nullable=False)
    version = Column(Integer, default=1, nullable=False)
    is_deleted = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("ix_knowledge_chunks_kb_uid_deleted", "kb_id", "uid", "is_deleted"),
        Index("ix_knowledge_chunks_embedding", "embedding_model", "embedding_version"),
    )


class Group(Base):
    """组表 — 为 resource_permissions 的 group 主体提供实体支撑 (对齐企业 IdP SCIM Group).

    支持 parent_id 嵌套 (对应 SpiceDB group#parent 递归继承), 数据由 SCIM 同步写入.
    """

    __tablename__ = "groups"

    id = Column(String(64), primary_key=True)
    tenant_id = Column(String(64), index=True, nullable=False)
    name = Column(String(256), nullable=False)
    parent_id = Column(String(64), nullable=True, index=True)
    external_id = Column(String(256), nullable=True, index=True)
    is_deleted = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("ix_groups_tenant_deleted", "tenant_id", "is_deleted"),
        Index("ix_groups_tenant_external", "tenant_id", "external_id"),
    )


class GroupMember(Base):
    """组成员表 — user↔group 多对多映射 (SCIM 同步的成员关系落库于此).

    是 group 授权链路的数据源: 用户属于哪些组, 由该表决定 (早期共享概念无数据源, 已统一为 group).
    """

    __tablename__ = "group_members"

    id = Column(String(64), primary_key=True)
    group_id = Column(String(64), nullable=False, index=True)
    uid = Column(String(64), nullable=False, index=True)
    tenant_id = Column(String(64), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)

    __table_args__ = (
        UniqueConstraint("group_id", "uid", name="uq_group_members_group_uid"),
        Index("ix_group_members_uid_tenant", "uid", "tenant_id"),
    )


class ResourcePermission(Base):
    """统一资源权限表 (ReBAC).

    替代 KnowledgeBaseACL 与 AgentConfigInstance.share_* 字段.
    一条记录表示: 某主体(subject) 对 某资源(resource) 拥有某角色(role).
    """

    __tablename__ = "resource_permissions"

    id = Column(String(64), primary_key=True)
    resource_type = Column(String(32), nullable=False, index=True)
    resource_id = Column(String(64), nullable=False, index=True)
    subject_type = Column(String(16), nullable=False, index=True)
    subject_id = Column(String(64), nullable=False, index=True)
    role = Column(String(16), nullable=False, default="viewer")
    tenant_id = Column(String(64), index=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)

    __table_args__ = (
        Index(
            "ix_resource_permissions_resource_subject",
            "resource_type",
            "resource_id",
            "subject_type",
            "subject_id",
            unique=True,
        ),
        Index(
            "ix_resource_permissions_subject",
            "subject_type",
            "subject_id",
        ),
    )


class KnowledgeChunkVersion(Base):
    __tablename__ = "knowledge_chunk_versions"

    id = Column(String(64), primary_key=True)
    chunk_id = Column(String(64), index=True, nullable=False)
    kb_id = Column(String(64), index=True, nullable=False)
    uid = Column(String(64), index=True, nullable=False)
    version = Column(Integer, nullable=False)
    content = Column(Text, nullable=False)
    metadata_snapshot = Column(JSONB, default=dict, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)


class KnowledgeIngestTask(Base):
    __tablename__ = "knowledge_ingest_tasks"

    id = Column(String(64), primary_key=True)
    kb_id = Column(String(64), index=True, nullable=False)
    uid = Column(String(64), index=True, nullable=False)
    file_path = Column(String(1024), nullable=False)
    file_name = Column(String(512), nullable=True)
    chunking_strategy = Column(String(32), nullable=True)
    status = Column(String(32), default="pending", index=True, nullable=False)
    file_id = Column(String(64), nullable=True)
    chunks_written = Column(Integer, default=0)
    error_message = Column(Text, nullable=True)
    parent_id = Column(String(64), nullable=True)
    retry_count = Column(Integer, default=0, nullable=False)
    lock_owner = Column(String(128), nullable=True)
    lock_expires_at = Column(DateTime(timezone=True), nullable=True)
    progress_percent = Column(Integer, default=0, nullable=False)
    priority = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (Index("ix_knowledge_ingest_tasks_status_kb", "status", "kb_id"),)


class KnowledgeReindexTask(Base):
    __tablename__ = "knowledge_reindex_tasks"

    id = Column(String(64), primary_key=True)
    kb_id = Column(String(64), index=True, nullable=False)
    uid = Column(String(64), index=True, nullable=False)
    old_model = Column(String(128), nullable=False)
    new_model = Column(String(128), nullable=False)
    status = Column(String(32), default="PENDING", index=True, nullable=False)
    total_chunks = Column(Integer, default=0, nullable=False)
    processed_chunks = Column(Integer, default=0, nullable=False)
    failed_chunks = Column(Integer, default=0, nullable=False)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), default=utc_now)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)

    __table_args__ = (Index("ix_knowledge_reindex_tasks_status_kb", "status", "kb_id"),)


class KnowledgeGraphEntity(Base):
    __tablename__ = "knowledge_graph_entities"
    __table_args__ = (UniqueConstraint("uid", "kb_id", "name", name="uq_kge_uid_kb_name"),)

    id = Column(String(64), primary_key=True)
    uid = Column(String(64), index=True, nullable=False)
    kb_id = Column(String(64), index=True, nullable=True)
    name = Column(String(256), nullable=False)
    entity_type = Column(String(64), nullable=True)
    extra_metadata = Column(JSONB, default=dict, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)


class KnowledgeGraphRelation(Base):
    __tablename__ = "knowledge_graph_relations"
    __table_args__ = (
        UniqueConstraint(
            "uid",
            "kb_id",
            "source_entity_id",
            "target_entity_id",
            "relation_type",
            name="uq_kgr_composite",
        ),
    )

    id = Column(String(64), primary_key=True)
    uid = Column(String(64), index=True, nullable=True)
    kb_id = Column(String(64), index=True, nullable=True)
    source_entity_id = Column(String(64), index=True, nullable=False)
    target_entity_id = Column(String(64), index=True, nullable=False)
    relation_type = Column(String(128), nullable=False)
    extra_metadata = Column(JSONB, default=dict, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)


class AgentRunStep(Base):
    __tablename__ = "agent_run_steps"

    id = Column(String(64), primary_key=True)
    run_id = Column(String(64), index=True, nullable=False)
    span_id = Column(String(64), nullable=True)
    step_order = Column(Integer, nullable=False, default=0)
    agent_id = Column(String(64), index=True, nullable=True)
    dag_node_id = Column(String(64), nullable=True)
    step_type = Column(String(32), index=True, nullable=False)
    input_json = Column(JSONB, default=dict, nullable=True)
    output_json = Column(JSONB, default=dict, nullable=True)
    tokens_input = Column(Integer, nullable=True)
    tokens_output = Column(Integer, nullable=True)
    latency_ms = Column(Integer, nullable=True)
    status = Column(String(32), default="pending", index=True)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    ended_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)

    __table_args__ = (Index("ix_run_steps_run_order", "run_id", "step_order"),)


class RunApprovalRequest(Base):
    __tablename__ = "run_approval_requests"

    id = Column(String(64), primary_key=True)
    run_id = Column(String(64), index=True, nullable=False)
    step_id = Column(String(64), index=True, nullable=True)
    uid = Column(String(64), index=True, nullable=False)
    tool_name = Column(String(128), nullable=False)
    tool_args = Column(JSONB, default=dict, nullable=False)
    args_hash = Column(String(64), nullable=True)
    risk_level = Column(Integer, nullable=True)
    status = Column(String(32), default="pending", index=True, nullable=False)
    approver_id = Column(String(128), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    reason = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)

    __table_args__ = (Index("ix_approval_run_status", "run_id", "status"),)


class RunWebhookSubscription(Base):
    __tablename__ = "run_webhook_subscriptions"

    id = Column(String(64), primary_key=True)
    uid = Column(String(64), index=True, nullable=False)
    event_types = Column(JSONB, default=list, nullable=False)
    url = Column(String(512), nullable=False)
    secret = Column(String(256), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)


class RunWebhookDelivery(Base):
    __tablename__ = "run_webhook_deliveries"

    id = Column(String(64), primary_key=True)
    subscription_id = Column(String(64), index=True, nullable=False)
    run_id = Column(String(64), index=True, nullable=False)
    event_type = Column(String(64), index=True, nullable=False)
    payload_json = Column(JSONB, default=dict, nullable=False)
    attempt = Column(Integer, default=1, nullable=False)
    status = Column(String(32), default="pending", index=True, nullable=False)
    response_code = Column(Integer, nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)


class AgentSkill(Base):
    __tablename__ = "agent_skills"

    id = Column(String(64), primary_key=True)
    skill_id = Column(String(128), index=True, nullable=False)
    name = Column(String(256), nullable=False)
    description = Column(Text, nullable=True)
    source = Column(String(32), default="builtin", nullable=False)
    input_schema = Column(JSONB, default=dict, nullable=False)
    output_schema = Column(JSONB, default=dict, nullable=False)
    required_permissions = Column(JSONB, default=list, nullable=False)
    risk_level = Column(Integer, default=0, nullable=False)
    requires_approval = Column(Boolean, default=False, nullable=False)
    manifest_json = Column(JSONB, default=dict, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)


class AgentManifest(Base):
    __tablename__ = "agent_manifests"

    id = Column(String(64), primary_key=True)
    agent_id = Column(String(128), index=True, nullable=False)
    uid = Column(String(64), index=True, nullable=False)
    name = Column(String(256), nullable=False)
    description = Column(Text, nullable=True)
    capabilities = Column(JSONB, default=list, nullable=False)
    system_prompt = Column(Text, nullable=True)
    tools = Column(JSONB, default=list, nullable=False)
    memory_scope = Column(String(32), default="none", nullable=False)
    risk_level = Column(Integer, default=0, nullable=False)
    requires_approval = Column(JSONB, default=dict, nullable=False)
    version = Column(String(32), default="1.0.0", nullable=False)
    config_json = Column(JSONB, default=dict, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class AgentCheckpoint(Base):
    __tablename__ = "agent_checkpoints"

    checkpoint_id = Column(String(64), primary_key=True)
    thread_id = Column(String(128), index=True, nullable=False)
    parent_id = Column(String(64), nullable=True)
    full_state = Column(JSONB, nullable=True)
    state_sha256 = Column(String(64), nullable=False)
    is_full = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)


class RunEvaluation(Base):
    __tablename__ = "run_evaluations"

    id = Column(String(64), primary_key=True)
    run_id = Column(String(64), index=True, nullable=False)
    level = Column(String(8), nullable=False)
    passed = Column(Boolean, nullable=False)
    quality_score = Column(Float, nullable=False)
    dimensions = Column(JSONB, default=dict, nullable=False)
    notes = Column(JSONB, default=list, nullable=False)
    judge_mode = Column(String(64), nullable=False)
    evaluated_at = Column(DateTime(timezone=True), default=utc_now)


class RunBlackboardEntry(Base):
    __tablename__ = "run_blackboard_entries"

    id = Column(String(64), primary_key=True)
    run_id = Column(String(64), index=True, nullable=False)
    entry_key = Column(String(256), nullable=False)
    entry_value = Column(JSONB, nullable=True)
    written_by = Column(String(128), nullable=False)
    version = Column(Integer, default=1, nullable=False)
    written_at = Column(DateTime(timezone=True), default=utc_now)


A2A_TASK_TERMINAL_STATUSES = frozenset({"completed", "failed", "canceled"})


class A2ATaskRecord(Base):
    __tablename__ = "a2a_tasks"

    id = Column(String(128), primary_key=True)
    status = Column(String(32), nullable=False, default="submitted", index=True)
    agent_name = Column(String(128), nullable=True, index=True)
    input_data = Column(JSONB, nullable=True)
    output_data = Column(JSONB, nullable=True)
    extra_metadata = Column(JSONB, nullable=True)
    history = Column(JSONB, nullable=False, default=list)
    run_id = Column(String(128), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (Index("ix_a2a_tasks_status_agent", "status", "agent_name"),)


class AgentMarketStats(Base):
    __tablename__ = "agent_market_stats"

    id = Column(Integer, primary_key=True, autoincrement=True)
    agent_id = Column(String(128), unique=True, index=True, nullable=False)
    total_calls = Column(Integer, nullable=False, default=0)
    successes = Column(Integer, nullable=False, default=0)
    total_latency_ms = Column(Integer, nullable=False, default=0)
    total_tokens = Column(Integer, nullable=False, default=0)
    last_success_at = Column(DateTime(timezone=True), nullable=True)
    last_failure_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class TenantRecord(Base):
    __tablename__ = "tenants"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(String(64), unique=True, index=True, nullable=False)
    name = Column(String(256), nullable=False)
    plan = Column(String(32), nullable=False, default="free")
    api_key_hash = Column(String(128), nullable=True, index=True)
    api_key_hash_secondary = Column(String(128), nullable=True, index=True)
    is_active = Column(Boolean, nullable=False, default=True)
    quota = Column(JSONB, nullable=False, default=dict)
    usage = Column(JSONB, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class SandboxSessionRecord(Base):
    __tablename__ = "sandbox_sessions"

    session_id = Column(String(64), primary_key=True)
    tenant_id = Column(String(64), index=True, nullable=False, default="default")
    uid = Column(String(128), index=True, nullable=True)
    thread_id = Column(String(128), index=True, nullable=True)
    mode = Column(String(16), nullable=False, default="local")
    workdir = Column(String(512), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    command_count = Column(Integer, nullable=False, default=0)
    extra_metadata = Column(JSONB, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class SandboxCommandHistory(Base):
    __tablename__ = "sandbox_command_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String(64), index=True, nullable=False)
    tenant_id = Column(String(64), index=True, nullable=False, default="default")
    command = Column(Text, nullable=False)
    exit_code = Column(Integer, nullable=True)
    stdout = Column(Text, nullable=True)
    stderr = Column(Text, nullable=True)
    execution_time_ms = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, index=True)


class RunEvent(Base):
    __tablename__ = "run_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String(64), index=True, nullable=False)
    seq = Column(Integer, nullable=False)
    event_type = Column(String(128), nullable=False)
    payload = Column(JSONB, nullable=False)
    thread_id = Column(String(64), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, index=True)


class KnowledgeBenchmark(Base):
    __tablename__ = "knowledge_benchmarks"

    id = Column(String(64), primary_key=True)
    uid = Column(String(64), index=True, nullable=False)
    kb_id = Column(String(64), index=True, nullable=False)
    query = Column(Text, nullable=False)
    expected_answer = Column(Text, nullable=True)
    expected_chunk_ids = Column(JSONB, default=list, nullable=False)
    expected_keywords = Column(JSONB, default=list, nullable=False)
    difficulty = Column(String(16), default="medium", nullable=False)
    source_chunk_id = Column(String(64), nullable=True)
    source_file_id = Column(String(64), nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class KnowledgeEvaluationRun(Base):
    __tablename__ = "knowledge_evaluation_runs"

    id = Column(String(64), primary_key=True)
    uid = Column(String(64), index=True, nullable=False)
    kb_ids = Column(JSONB, default=list, nullable=False)
    strategy = Column(String(32), default="hybrid_rerank", nullable=False)
    top_k = Column(Integer, default=10, nullable=False)
    total_queries = Column(Integer, default=0, nullable=False)
    status = Column(String(32), default="pending", index=True, nullable=False)
    hits_at_k = Column(JSONB, default=dict, nullable=False)
    recall_at_k = Column(JSONB, default=dict, nullable=False)
    mrr = Column(Float, default=0.0, nullable=False)
    ndcg_at_k = Column(JSONB, default=dict, nullable=False)
    keyword_recall = Column(Float, default=0.0, nullable=False)
    avg_latency_ms = Column(Float, default=0.0, nullable=False)
    llm_judge_avg_overall = Column(Float, default=0.0, nullable=True)
    llm_judge_avg_faithfulness = Column(Float, default=0.0, nullable=True)
    llm_judge_avg_completeness = Column(Float, default=0.0, nullable=True)
    llm_judge_avg_relevance = Column(Float, default=0.0, nullable=True)
    llm_judge_avg_groundedness = Column(Float, default=0.0, nullable=True)
    notes = Column(JSONB, default=list, nullable=False)
    error_message = Column(Text, nullable=True)
    triggered_by = Column(String(64), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)

class KnowledgePromptTemplate(Base):
    __tablename__ = "knowledge_prompt_templates"

    id = Column(String(64), primary_key=True)
    uid = Column(String(64), index=True, nullable=False)
    name = Column(String(128), nullable=False)
    description = Column(Text, nullable=True)
    scene = Column(String(32), default="chat", index=True, nullable=False)
    template_text = Column(Text, nullable=False)
    context_prefix = Column(Text, nullable=True)
    context_suffix = Column(Text, nullable=True)
    question_prefix = Column(String(32), default="", nullable=True)
    variable_schema = Column(JSONB, default=dict, nullable=False)
    variables = Column(JSONB, default=dict, nullable=False)
    is_default = Column(Boolean, default=False, nullable=False)
    version = Column(Integer, default=1, nullable=False)
    is_system = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class AgentMemoryEntry(Base):
    __tablename__ = "agent_memory_entries"

    id = Column(String(64), primary_key=True)
    uid = Column(String(64), index=True, nullable=False)
    agent_slug = Column(String(128), index=True, nullable=True)
    name = Column(String(512), nullable=False, default="", comment="实体名/事实标题")
    value = Column(Text, nullable=False, comment="事实内容")
    source = Column(String(128), nullable=False, default="auto_distilled")
    kind = Column(String(32), nullable=False, default="semantic", index=True)
    scope = Column(String(32), nullable=False, default="user",
                   comment="作用域：session | user | agent | org")
    entity = Column(String(256), nullable=True, index=True, comment="实体标识，用于冲突消解")
    embedding = Column(Vector(1024), nullable=True)
    content_tsv = Column(TSVECTOR, nullable=True, comment="PG全文检索向量")
    confidence = Column(Float, nullable=False, default=0.6)
    quality_score = Column(Float, nullable=False, default=0.5, comment="质量分")
    valid_from = Column(DateTime(timezone=True), nullable=True, comment="事实生效时间")
    valid_to = Column(DateTime(timezone=True), nullable=True, comment="事实失效时间，NULL=持续有效")
    known_at = Column(DateTime(timezone=True), default=utc_now, comment="系统获知该事实的时间")
    is_core = Column(Boolean, default=False, nullable=False, comment="是否常驻Core Memory")
    core_priority = Column(Integer, default=0, nullable=False, comment="Core Memory内排序优先级")
    tags = Column(JSONB, default=list, nullable=False)
    extra_metadata = Column(JSONB, default=dict, nullable=False)
    access_count = Column(Integer, nullable=False, default=0)
    last_accessed_at = Column(DateTime(timezone=True), nullable=True)
    is_archived = Column(Boolean, default=False, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("ix_agent_memory_uid_kind", "uid", "kind"),
        Index("ix_ame_uid_kind_scope", "uid", "kind", "scope"),
        Index("ix_ame_entity", "entity"),
        Index("ix_ame_tsv", "content_tsv", postgresql_using="gin"),
    )


class AgentProceduralEntry(Base):
    __tablename__ = "agent_procedural_entries"

    id = Column(String(64), primary_key=True)
    uid = Column(String(64), index=True, nullable=False)
    agent_slug = Column(String(128), index=True, nullable=True)
    scope = Column(String(32), nullable=False, default="agent",
                   comment="作用域：session | user | agent | org")

    trigger = Column(Text, nullable=True, comment="触发该流程的用户诉求模式")
    name = Column(String(256), nullable=False, default="")
    content = Column(Text, nullable=False, comment="执行步骤/工具调用套路")
    plan_graph = Column(JSONB, default=dict, nullable=False)
    embedding = Column(Vector(1024), nullable=True)
    content_tsv = Column(TSVECTOR, nullable=True, comment="PG全文检索向量")
    extra_metadata = Column(JSONB, default=dict, nullable=False)

    success_count = Column(Integer, nullable=False, default=0)
    fail_count = Column(Integer, nullable=False, default=0)
    confidence = Column(Float, nullable=False, default=0.6)
    quality_score = Column(Float, nullable=False, default=0.5, comment="质量分")

    access_count = Column(Integer, nullable=False, default=0)
    last_accessed_at = Column(DateTime(timezone=True), nullable=True)
    is_archived = Column(Boolean, default=False, nullable=False, index=True)

    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("ix_agent_procedural_uid", "uid"),
        Index("ix_proc_uid_scope", "uid", "scope"),
        Index("ix_proc_tsv", "content_tsv", postgresql_using="gin"),
    )


class AgentConfigInstance(Base):
    """Agent 配置实例 (骨架 + config + 权限 → 用户级实例)."""

    __tablename__ = "agent_config_instances"

    id = Column(String(64), primary_key=True)
    manifest_slug = Column(String(256), nullable=False, index=True)
    tenant_id = Column(String(64), nullable=False, index=True)
    owner_user_id = Column(String(64), nullable=False, index=True)

    config_overrides_json = Column(JSONB, default=dict, nullable=False)

    is_subagent = Column(Boolean, nullable=False, default=False)
    referenced_subagents = Column(JSONB, default=list, nullable=False)

    version = Column(String(32), nullable=False, default="1.0.0")
    icon_url = Column(String(512), nullable=True)
    description = Column(Text, nullable=True)
    is_default = Column(Boolean, nullable=False, default=False)

    preferred_execution_mode = Column(String(32), nullable=True)

    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("ix_agent_config_tenant_owner", "tenant_id", "owner_user_id"),
        Index("ix_agent_config_manifest", "manifest_slug"),
    )



class PlanMemoryEntryORM(Base):
    """Phase 5: PlanMemory 持久化 ORM 模型."""

    __tablename__ = "plan_memory_entries"

    id = Column(String(64), primary_key=True)
    tenant_id = Column(String(64), nullable=False, index=True)

    user_query = Column(Text, nullable=False)
    query_embedding = Column(Vector(1024), nullable=True)
    dag_plan_json = Column(Text, nullable=False)

    complexity_level = Column(String(16), nullable=False, default="L2")
    plan_type = Column(String(64), nullable=False, default="")
    primary_agent = Column(String(128), nullable=False, default="")
    sub_agents = Column(Text, nullable=False, default="[]")

    success = Column(Boolean, nullable=False, default=True)
    total_latency_ms = Column(Float, nullable=False, default=0.0)
    wave_count = Column(Integer, nullable=False, default=0)
    node_count = Column(Integer, nullable=False, default=0)

    created_at = Column(DateTime(timezone=True), default=utc_now, index=True)

    __table_args__ = (
        Index("ix_plan_memory_tenant_created", "tenant_id", "created_at"),
    )


class FlowDefinitionModel(Base):
    """Phase 2 (Workflow-Led): FlowDefinition 持久化 ORM 模型."""

    __tablename__ = "flow_definitions"

    id = Column(String(128), primary_key=True)
    flow_id = Column(String(128), nullable=False, index=True)
    name = Column(String(256), nullable=False, default="")
    description = Column(Text, nullable=False, default="")
    version = Column(String(64), nullable=False, default="1.0.0")
    status = Column(String(32), nullable=False, default="draft", index=True)
    start_node_id = Column(String(128), nullable=False, default="start")
    end_node_id = Column(String(128), nullable=False, default="end")
    metadata_ = Column("metadata", JSONB, default=dict, nullable=False)
    nodes = Column(JSONB, default=list, nullable=False)
    edges = Column(JSONB, default=list, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("flow_id", "version", name="uq_flow_id_version"),
    )


class ConversationSummaryNode(Base):
    __tablename__ = "conversation_summary_nodes"

    id = Column(String(64), primary_key=True)
    conversation_thread_id = Column(String(64), index=True, nullable=False)
    parent_id = Column(String(64), index=True, nullable=True, comment="父节点ID，NULL=根节点")
    node_type = Column(String(16), nullable=False, default="turn", comment="leaf | internal | root")
    message_id = Column(Integer, nullable=True, index=True, comment="叶子节点关联的 messages.id")
    summary = Column(Text, nullable=True, comment="该节点对应的摘要/消息文本")
    level = Column(Integer, nullable=False, default=0, comment="0=叶子")
    position = Column(Integer, nullable=False, default=0)
    embedding = Column(Vector(1024), nullable=True)
    token_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("ix_conv_summary_thread_level", "conversation_thread_id", "level"),
    )


class EpisodicMemoryEntry(Base):
    __tablename__ = "episodic_memory_entries"

    id = Column(String(64), primary_key=True)
    uid = Column(String(64), index=True, nullable=False)
    agent_slug = Column(String(128), index=True, nullable=True)
    scope = Column(String(32), nullable=False, default="user",
                   comment="作用域：session | user | agent | org")

    title = Column(String(512), nullable=False)
    content = Column(Text, nullable=False, comment="事件详情：诉求+过程+结果")
    scene_tags = Column(JSONB, default=list, nullable=False, comment="场景标签")
    context_constraints = Column(JSONB, default=dict, nullable=False, comment="上下文约束")
    outcome = Column(String(16), nullable=True, comment="success | failure | partial")

    embedding = Column(Vector(1024), nullable=True)
    content_tsv = Column(TSVECTOR, nullable=True, comment="PG全文检索向量")
    confidence = Column(Float, nullable=False, default=0.5)
    quality_score = Column(Float, nullable=False, default=0.5, comment="质量分，用于衰减归档")

    source_run_id = Column(String(64), nullable=True)
    source_thread_id = Column(String(64), nullable=True)
    occurred_at = Column(DateTime(timezone=True), nullable=True)
    access_count = Column(Integer, nullable=False, default=0)
    last_accessed_at = Column(DateTime(timezone=True), nullable=True)
    is_archived = Column(Boolean, default=False, nullable=False, index=True)

    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("ix_episodic_uid_scope", "uid", "scope"),
        Index("ix_episodic_tsv", "content_tsv", postgresql_using="gin"),
    )


class MemoryAuditLog(Base):
    __tablename__ = "memory_audit_logs"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    memory_type = Column(String(32), nullable=False, index=True,
                         comment="semantic | procedural | episodic | core")
    memory_id = Column(String(64), nullable=False, index=True)
    action = Column(String(16), nullable=False, comment="create | update | archive | delete")
    old_value = Column(Text, nullable=True)
    new_value = Column(Text, nullable=True)
    source = Column(String(32), nullable=False,
                    comment="distiller | agent_tool | critic | quality_service | manual")
    operator_uid = Column(String(64), nullable=True)
    run_id = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False, index=True)

    __table_args__ = (
        Index("ix_audit_memory_type_id", "memory_type", "memory_id"),
        Index("ix_audit_action", "action"),
        Index("ix_audit_created_at", "created_at"),
    )


class RiskProfile(Base):
    """主体风险画像 (7.4.7): uid/tenant 的 risk_level, Redis 热数据 + PG 持久化.

    异常行为命中规则 → 升级 risk_level → ABAC 自动收紧; 观察期无异常 → 回落.
    """
    __tablename__ = "risk_profiles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    subject_type = Column(String(32), nullable=False, default="user", server_default="user", index=True)
    subject_id = Column(String(64), nullable=False, index=True)
    tenant_id = Column(String(64), nullable=False, default="global", server_default="global", index=True)
    risk_level = Column(String(16), nullable=False, default="low", server_default="low")
    reason = Column(Text, nullable=True)
    last_event_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("subject_type", "subject_id", name="uq_risk_profiles_subject"),
    )


class AuditLog(Base):
    """7.9 权限审计落库 + 分层归因 (rbac|rebac|abac|infra). 追加写, 无 update/delete API."""

    __tablename__ = "audit_logs"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    event_type = Column(String(64), nullable=False, index=True)
    tenant_id = Column(String(64), nullable=False, default="global", server_default="global", index=True)
    uid = Column(String(64), nullable=True, index=True)
    resource_type = Column(String(64), nullable=True, index=True)
    resource_id = Column(String(256), nullable=True, index=True)
    action = Column(String(64), nullable=True)
    result = Column(String(16), nullable=True, comment="allow|deny|success|failure")
    layer = Column(String(16), nullable=True, index=True, comment="rbac|rebac|abac|infra")
    metadata_json = Column(JSONB, nullable=True)
    ip = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False, index=True)

    __table_args__ = (
        Index("ix_audit_logs_tenant_event", "tenant_id", "event_type"),
    )


class UnifiedConfig(Base):
    """安全域单行嵌套 JSONB 配置: 主键 config_group, config_value 为该组完整 JSON 对象.

    结构与 ConfigDomainLoader / federation / observability 的读写约定一致
    (ON CONFLICT (config_group) 单行 upsert). Alembic 主链因迁移顺序损坏无法在空库
    独立 upgrade head, 故由 create_all 兜底建表 + stamp head 标记版本, 生产/本地
    双模式均走同一路径. updated_at 提供 server_default 以兼容省略该列的原生 INSERT.
    """

    __tablename__ = "unified_config"

    config_group = Column(String(64), primary_key=True)
    config_value = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    version = Column(Integer, nullable=False, server_default=text("1"))
    updated_at = Column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
        server_default=text("NOW()"),
    )

    __table_args__ = (
        Index("ix_unified_config_value_gin", "config_value", postgresql_using="gin"),
    )


class UnifiedRuntimeConfig(Base):
    """运行时域单行嵌套 JSONB 配置: 热加载链路
    (pg_notify 'config_change' → pg_redis_relay → Redis → ConfigDomainLoader) 的落库载体."""

    __tablename__ = "unified_runtime_config"

    config_group = Column(String(64), primary_key=True)
    config_value = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    version = Column(Integer, nullable=False, server_default=text("1"))
    updated_at = Column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
        server_default=text("NOW()"),
    )

    __table_args__ = (
        Index("ix_unified_runtime_config_value_gin", "config_value", postgresql_using="gin"),
    )


# ── 权限矩阵配置表 (矩阵动态化: 表为配置源, 判定走内存缓存, 代码常量兜底) ──
# 矩阵2: 系统级动作 → 允许的系统角色 (RBAC 粗粒度入口)
class AuthzSystemActionRole(Base):
    """矩阵2: 系统级功能动作 → 允许的系统角色集合.

    表为配置源, 由 AuthzMatrixStore 加载到内存供 system_action_allowed 判定;
    表为空/加载失败时回退 roles.py 中的 SYSTEM_ACTION_ROLES 常量, 不放宽.
    """

    __tablename__ = "authz_system_action_roles"

    action = Column(String(64), primary_key=True)
    role = Column(String(32), primary_key=True)
    description = Column(String(256), nullable=True)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)


# 矩阵4: 资源类型 × 资源角色 → 可执行动作集合 (ReBAC 角色翻译)
class AuthzResourceRoleAction(Base):
    """矩阵4: 资源类型 × 资源角色 → 可执行动作集合.

    表为配置源, 由 AuthzMatrixStore 加载到内存供 role_permissions 判定 (PG 适配器).
    注意: SpiceDB 模式下动作翻译由 SPICEDB_SCHEMA 完成, 本表种子须与 schema 的
    permission 定义保持语义一致; 变更本表时须同步评估 schema. 回退 RESOURCE_ROLE_PERMISSIONS.
    """

    __tablename__ = "authz_resource_role_actions"

    resource_type = Column(String(32), primary_key=True)
    role = Column(String(32), primary_key=True)
    action = Column(String(64), primary_key=True)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)


# 矩阵7: 风险等级 → 收紧 (禁止) 的动作集合 (ABAC 风险门)
class AuthzRiskGateRule(Base):
    """矩阵7: 风险等级 → 在该等级下被收紧 (禁止) 的动作集合.

    表为配置源, 由 AuthzMatrixStore 加载, 供 abac_risk_gate 使用;
    回退 roles.py 中的 RISK_GATE_ELEVATED_ACTIONS / RISK_GATE_HIGH_ACTIONS.
    """

    __tablename__ = "authz_risk_gate_rules"

    risk_level = Column(String(16), primary_key=True, comment="low|elevated|high")
    action = Column(String(64), primary_key=True)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)


# 矩阵8a: 资源密级 → 允许访问的角色集合 (白名单, restricted 及以上)
class AuthzClassificationAllowedRole(Base):
    """矩阵8a: 资源密级 → 该密级及以上允许访问的角色集合 (白名单).

    表为配置源, 由 AuthzMatrixStore 加载, 供 abac_risk_gate 的密级收紧使用;
    行缺失视为无授权 → 拒绝. 回退 roles.py 中的 CLASSIFICATION_RESTRICTED_ALLOWED_ROLES.
    """

    __tablename__ = "authz_classification_allowed_roles"

    classification = Column(String(32), primary_key=True, comment="public|internal|confidential|restricted")
    role = Column(String(32), primary_key=True)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)


# 矩阵8b: 资源密级 → 禁止的动作集合 (黑名单, confidential 及以上)
class AuthzClassificationDeniedAction(Base):
    """矩阵8b: 资源密级 → 该密级及以上被禁止的动作集合 (黑名单).

    表为配置源, 由 AuthzMatrixStore 加载, 供 abac_risk_gate 的密级收紧使用;
    行缺失视为无禁止动作 → 放行 (不收紧). 回退 roles.py 中的
    CLASSIFICATION_CONFIDENTIAL_DENIED_ACTIONS.
    """

    __tablename__ = "authz_classification_denied_actions"

    classification = Column(String(32), primary_key=True, comment="public|internal|confidential|restricted")
    action = Column(String(64), primary_key=True)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)