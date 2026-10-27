"""add all missing model tables (28)

Revision ID: t1u2v3w4x5y6
Revises: s1t2u3v4w5x6
Create Date: 2026-10-27

Fill model tables previously only created by create_all fallback.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "t1u2v3w4x5y6"
down_revision = "s1t2u3v4w5x6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "a2a_tasks",
        sa.Column("id", sa.String(128), nullable=False, primary_key=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("agent_name", sa.String(128), nullable=True),
        sa.Column("input_data", postgresql.JSONB, nullable=True),
        sa.Column("output_data", postgresql.JSONB, nullable=True),
        sa.Column("extra_metadata", postgresql.JSONB, nullable=True),
        sa.Column("history", postgresql.JSONB, nullable=False),
        sa.Column("run_id", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_a2a_tasks_status_agent", "a2a_tasks", ["status", "agent_name"], unique=False, if_not_exists=True)
    op.create_index("ix_a2a_tasks_run_id", "a2a_tasks", ["run_id"], unique=False, if_not_exists=True)
    op.create_index("ix_a2a_tasks_status", "a2a_tasks", ["status"], unique=False, if_not_exists=True)
    op.create_index("ix_a2a_tasks_agent_name", "a2a_tasks", ["agent_name"], unique=False, if_not_exists=True)

    op.create_table(
        "agent_checkpoints",
        sa.Column("checkpoint_id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("thread_id", sa.String(128), nullable=False),
        sa.Column("parent_id", sa.String(64), nullable=True),
        sa.Column("full_state", postgresql.JSONB, nullable=True),
        sa.Column("state_sha256", sa.String(64), nullable=False),
        sa.Column("is_full", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_agent_checkpoints_thread_id", "agent_checkpoints", ["thread_id"], unique=False, if_not_exists=True)

    op.create_table(
        "agent_manifests",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("agent_id", sa.String(128), nullable=False),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("capabilities", postgresql.JSONB, nullable=False),
        sa.Column("system_prompt", sa.Text(), nullable=True),
        sa.Column("tools", postgresql.JSONB, nullable=False),
        sa.Column("memory_scope", sa.String(32), nullable=False),
        sa.Column("risk_level", sa.Integer(), nullable=False),
        sa.Column("requires_approval", postgresql.JSONB, nullable=False),
        sa.Column("version", sa.String(32), nullable=False),
        sa.Column("config_json", postgresql.JSONB, nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_agent_manifests_agent_id", "agent_manifests", ["agent_id"], unique=False, if_not_exists=True)
    op.create_index("ix_agent_manifests_uid", "agent_manifests", ["uid"], unique=False, if_not_exists=True)

    op.create_table(
        "agent_market_stats",
        sa.Column("id", sa.Integer(), nullable=False, primary_key=True),
        sa.Column("agent_id", sa.String(128), nullable=False),
        sa.Column("total_calls", sa.Integer(), nullable=False),
        sa.Column("successes", sa.Integer(), nullable=False),
        sa.Column("total_latency_ms", sa.Integer(), nullable=False),
        sa.Column("total_tokens", sa.Integer(), nullable=False),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_failure_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_agent_market_stats_agent_id", "agent_market_stats", ["agent_id"], unique=True, if_not_exists=True)

    op.create_table(
        "agent_run_steps",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("span_id", sa.String(64), nullable=True),
        sa.Column("step_order", sa.Integer(), nullable=False),
        sa.Column("agent_id", sa.String(64), nullable=True),
        sa.Column("dag_node_id", sa.String(64), nullable=True),
        sa.Column("step_type", sa.String(32), nullable=False),
        sa.Column("input_json", postgresql.JSONB, nullable=True),
        sa.Column("output_json", postgresql.JSONB, nullable=True),
        sa.Column("tokens_input", sa.Integer(), nullable=True),
        sa.Column("tokens_output", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(32), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_run_steps_run_order", "agent_run_steps", ["run_id", "step_order"], unique=False, if_not_exists=True)
    op.create_index("ix_agent_run_steps_step_type", "agent_run_steps", ["step_type"], unique=False, if_not_exists=True)
    op.create_index("ix_agent_run_steps_status", "agent_run_steps", ["status"], unique=False, if_not_exists=True)
    op.create_index("ix_agent_run_steps_run_id", "agent_run_steps", ["run_id"], unique=False, if_not_exists=True)
    op.create_index("ix_agent_run_steps_agent_id", "agent_run_steps", ["agent_id"], unique=False, if_not_exists=True)

    op.create_table(
        "agent_runs",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("conversation_thread_id", sa.String(64), nullable=False),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("agent_slug", sa.String(64), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("run_type", sa.String(32), nullable=False),
        sa.Column("runtime_scope_id", sa.String(64), nullable=True),
        sa.Column("created_by_run_id", sa.String(64), nullable=True),
        sa.Column("parent_thread_id", sa.String(64), nullable=True),
        sa.Column("owner_worker_id", sa.String(128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("input_payload", postgresql.JSONB, nullable=False),
        sa.Column("owner_info", postgresql.JSONB, nullable=False),
        sa.Column("execution_history", postgresql.JSONB, nullable=False),
        sa.Column("execution_tree", postgresql.JSONB, nullable=False),
        sa.Column("manifest", postgresql.JSONB, nullable=False),
        sa.Column("manifest_fingerprint", sa.String(64), nullable=True),
        sa.Column("plan_type", sa.String(32), nullable=True),
        sa.Column("plan_data", postgresql.JSONB, nullable=False),
        sa.Column("checkpoint_thread_id", sa.String(64), nullable=True),
        sa.Column("token_usage", postgresql.JSONB, nullable=False),
        sa.Column("error_type", sa.String(64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_agent_runs_parent_thread_id", "agent_runs", ["parent_thread_id"], unique=False, if_not_exists=True)
    op.create_index("ix_agent_runs_project_id", "agent_runs", ["project_id"], unique=False, if_not_exists=True)
    op.create_index("ix_agent_runs_conversation_thread_id", "agent_runs", ["conversation_thread_id"], unique=False, if_not_exists=True)
    op.create_index("ix_agent_runs_thread_type", "agent_runs", ["conversation_thread_id", "run_type"], unique=False, if_not_exists=True)
    op.create_index("ix_agent_runs_status_uid", "agent_runs", ["status", "uid"], unique=False, if_not_exists=True)
    op.create_index("ix_agent_runs_agent_slug", "agent_runs", ["agent_slug"], unique=False, if_not_exists=True)
    op.create_index("ix_agent_runs_uid", "agent_runs", ["uid"], unique=False, if_not_exists=True)
    op.create_index("ix_agent_runs_created_by_run_id", "agent_runs", ["created_by_run_id"], unique=False, if_not_exists=True)
    op.create_index("ix_agent_runs_status", "agent_runs", ["status"], unique=False, if_not_exists=True)
    op.create_index("ix_agent_runs_runtime_scope_id", "agent_runs", ["runtime_scope_id"], unique=False, if_not_exists=True)

    op.create_table(
        "agent_skills",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("skill_id", sa.String(128), nullable=False),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("input_schema", postgresql.JSONB, nullable=False),
        sa.Column("output_schema", postgresql.JSONB, nullable=False),
        sa.Column("required_permissions", postgresql.JSONB, nullable=False),
        sa.Column("risk_level", sa.Integer(), nullable=False),
        sa.Column("requires_approval", sa.Boolean(), nullable=False),
        sa.Column("manifest_json", postgresql.JSONB, nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_agent_skills_skill_id", "agent_skills", ["skill_id"], unique=False, if_not_exists=True)

    op.create_table(
        "conversations",
        sa.Column("id", sa.Integer(), nullable=False, primary_key=True),
        sa.Column("conversation_thread_id", sa.String(64), nullable=False),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(512), nullable=True),
        sa.Column("is_deleted", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_conversations_conversation_thread_id", "conversations", ["conversation_thread_id"], unique=True, if_not_exists=True)
    op.create_index("ix_conversations_project_id", "conversations", ["project_id"], unique=False, if_not_exists=True)
    op.create_index("ix_conversations_uid", "conversations", ["uid"], unique=False, if_not_exists=True)

    op.create_table(
        "knowledge_base_acls",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("kb_id", sa.String(64), nullable=False),
        sa.Column("owner_uid", sa.String(64), nullable=False),
        sa.Column("grantee_uid", sa.String(64), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_knowledge_base_acls_kb_grantee", "knowledge_base_acls", ["kb_id", "grantee_uid"], unique=True, if_not_exists=True)
    op.create_index("ix_knowledge_base_acls_kb_id", "knowledge_base_acls", ["kb_id"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_base_acls_grantee_uid", "knowledge_base_acls", ["grantee_uid"], unique=False, if_not_exists=True)

    op.create_table(
        "knowledge_benchmarks",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("kb_id", sa.String(64), nullable=False),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("expected_answer", sa.Text(), nullable=True),
        sa.Column("expected_chunk_ids", postgresql.JSONB, nullable=False),
        sa.Column("expected_keywords", postgresql.JSONB, nullable=False),
        sa.Column("difficulty", sa.String(16), nullable=False),
        sa.Column("source_chunk_id", sa.String(64), nullable=True),
        sa.Column("source_file_id", sa.String(64), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_knowledge_benchmarks_uid", "knowledge_benchmarks", ["uid"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_benchmarks_kb_id", "knowledge_benchmarks", ["kb_id"], unique=False, if_not_exists=True)

    op.create_table(
        "knowledge_chunk_versions",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("chunk_id", sa.String(64), nullable=False),
        sa.Column("kb_id", sa.String(64), nullable=False),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("metadata_snapshot", postgresql.JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_knowledge_chunk_versions_kb_id", "knowledge_chunk_versions", ["kb_id"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_chunk_versions_chunk_id", "knowledge_chunk_versions", ["chunk_id"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_chunk_versions_uid", "knowledge_chunk_versions", ["uid"], unique=False, if_not_exists=True)

    op.create_table(
        "knowledge_chunks",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("kb_id", sa.String(64), nullable=False),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("file_id", sa.String(64), nullable=True),
        sa.Column("parent_chunk_id", sa.String(64), nullable=True),
        sa.Column("chunk_index", sa.Integer(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", postgresql.ARRAY(sa.Float()), nullable=True),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("extra_metadata", postgresql.JSONB, nullable=False),
        sa.Column("embedding_model", sa.String(128), nullable=True),
        sa.Column("embedding_version", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_knowledge_chunks_kb_id", "knowledge_chunks", ["kb_id"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_chunks_uid", "knowledge_chunks", ["uid"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_chunks_embedding", "knowledge_chunks", ["embedding_model", "embedding_version"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_chunks_kb_uid_deleted", "knowledge_chunks", ["kb_id", "uid", "is_deleted"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_chunks_file_id", "knowledge_chunks", ["file_id"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_chunks_parent_chunk_id", "knowledge_chunks", ["parent_chunk_id"], unique=False, if_not_exists=True)

    op.create_table(
        "knowledge_evaluation_runs",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("kb_ids", postgresql.JSONB, nullable=False),
        sa.Column("strategy", sa.String(32), nullable=False),
        sa.Column("top_k", sa.Integer(), nullable=False),
        sa.Column("total_queries", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("hits_at_k", postgresql.JSONB, nullable=False),
        sa.Column("recall_at_k", postgresql.JSONB, nullable=False),
        sa.Column("mrr", sa.Float(), nullable=False),
        sa.Column("ndcg_at_k", postgresql.JSONB, nullable=False),
        sa.Column("keyword_recall", sa.Float(), nullable=False),
        sa.Column("avg_latency_ms", sa.Float(), nullable=False),
        sa.Column("llm_judge_avg_overall", sa.Float(), nullable=True),
        sa.Column("llm_judge_avg_faithfulness", sa.Float(), nullable=True),
        sa.Column("llm_judge_avg_completeness", sa.Float(), nullable=True),
        sa.Column("llm_judge_avg_relevance", sa.Float(), nullable=True),
        sa.Column("llm_judge_avg_groundedness", sa.Float(), nullable=True),
        sa.Column("notes", postgresql.JSONB, nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("triggered_by", sa.String(64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_knowledge_evaluation_runs_status", "knowledge_evaluation_runs", ["status"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_evaluation_runs_uid", "knowledge_evaluation_runs", ["uid"], unique=False, if_not_exists=True)

    op.create_table(
        "knowledge_files",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("kb_id", sa.String(64), nullable=False),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("filename", sa.String(512), nullable=False),
        sa.Column("source_path", sa.String(1024), nullable=True),
        sa.Column("content_type", sa.String(64), nullable=False),
        sa.Column("mime_type", sa.String(128), nullable=True),
        sa.Column("thumbnail_url", sa.String(1024), nullable=True),
        sa.Column("status", sa.String(32), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column("file_size", sa.Integer(), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=True),
        sa.Column("token_count", sa.Integer(), nullable=True),
        sa.Column("parser_config", postgresql.JSONB, nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("parent_id", sa.String(64), nullable=True),
        sa.Column("is_folder", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("graph_built", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_knowledge_files_kb_parent", "knowledge_files", ["kb_id", "parent_id", "is_folder"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_files_kb_hash", "knowledge_files", ["kb_id", "content_hash"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_files_kb_id", "knowledge_files", ["kb_id"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_files_status", "knowledge_files", ["status"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_files_kb_status", "knowledge_files", ["kb_id", "status"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_files_parent_id", "knowledge_files", ["parent_id"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_files_uid", "knowledge_files", ["uid"], unique=False, if_not_exists=True)

    op.create_table(
        "knowledge_graph_entities",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("kb_id", sa.String(64), nullable=True),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("entity_type", sa.String(64), nullable=True),
        sa.Column("extra_metadata", postgresql.JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_knowledge_graph_entities_uid", "knowledge_graph_entities", ["uid"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_graph_entities_kb_id", "knowledge_graph_entities", ["kb_id"], unique=False, if_not_exists=True)

    op.create_table(
        "knowledge_graph_relations",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("uid", sa.String(64), nullable=True),
        sa.Column("kb_id", sa.String(64), nullable=True),
        sa.Column("source_entity_id", sa.String(64), nullable=False),
        sa.Column("target_entity_id", sa.String(64), nullable=False),
        sa.Column("relation_type", sa.String(128), nullable=False),
        sa.Column("extra_metadata", postgresql.JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_knowledge_graph_relations_source_entity_id", "knowledge_graph_relations", ["source_entity_id"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_graph_relations_target_entity_id", "knowledge_graph_relations", ["target_entity_id"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_graph_relations_kb_id", "knowledge_graph_relations", ["kb_id"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_graph_relations_uid", "knowledge_graph_relations", ["uid"], unique=False, if_not_exists=True)

    op.create_table(
        "knowledge_prompt_templates",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("scene", sa.String(32), nullable=False),
        sa.Column("template_text", sa.Text(), nullable=False),
        sa.Column("context_prefix", sa.Text(), nullable=True),
        sa.Column("context_suffix", sa.Text(), nullable=True),
        sa.Column("question_prefix", sa.String(32), nullable=True),
        sa.Column("variable_schema", postgresql.JSONB, nullable=False),
        sa.Column("variables", postgresql.JSONB, nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("is_system", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_knowledge_prompt_templates_uid", "knowledge_prompt_templates", ["uid"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_prompt_templates_scene", "knowledge_prompt_templates", ["scene"], unique=False, if_not_exists=True)

    op.create_table(
        "knowledge_reindex_tasks",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("kb_id", sa.String(64), nullable=False),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("old_model", sa.String(128), nullable=False),
        sa.Column("new_model", sa.String(128), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("total_chunks", sa.Integer(), nullable=False),
        sa.Column("processed_chunks", sa.Integer(), nullable=False),
        sa.Column("failed_chunks", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_knowledge_reindex_tasks_status", "knowledge_reindex_tasks", ["status"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_reindex_tasks_kb_id", "knowledge_reindex_tasks", ["kb_id"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_reindex_tasks_status_kb", "knowledge_reindex_tasks", ["status", "kb_id"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_reindex_tasks_uid", "knowledge_reindex_tasks", ["uid"], unique=False, if_not_exists=True)

    op.create_table(
        "messages",
        sa.Column("id", sa.Integer(), nullable=False, primary_key=True),
        sa.Column("conversation_thread_id", sa.String(64), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_blocks", postgresql.JSONB, nullable=True),
        sa.Column("extra_metadata", postgresql.JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_messages_conversation_thread_id", "messages", ["conversation_thread_id"], unique=False, if_not_exists=True)

    op.create_table(
        "projects",
        sa.Column("id", sa.Integer(), nullable=False, primary_key=True),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_deleted", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_projects_uid", "projects", ["uid"], unique=False, if_not_exists=True)
    op.create_index("ix_projects_uid_deleted", "projects", ["uid", "is_deleted"], unique=False, if_not_exists=True)

    op.create_table(
        "run_approval_requests",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("step_id", sa.String(64), nullable=True),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("tool_name", sa.String(128), nullable=False),
        sa.Column("tool_args", postgresql.JSONB, nullable=False),
        sa.Column("args_hash", sa.String(64), nullable=True),
        sa.Column("risk_level", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("approver_id", sa.String(128), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_approval_run_status", "run_approval_requests", ["run_id", "status"], unique=False, if_not_exists=True)
    op.create_index("ix_run_approval_requests_uid", "run_approval_requests", ["uid"], unique=False, if_not_exists=True)
    op.create_index("ix_run_approval_requests_status", "run_approval_requests", ["status"], unique=False, if_not_exists=True)
    op.create_index("ix_run_approval_requests_run_id", "run_approval_requests", ["run_id"], unique=False, if_not_exists=True)
    op.create_index("ix_run_approval_requests_step_id", "run_approval_requests", ["step_id"], unique=False, if_not_exists=True)

    op.create_table(
        "run_blackboard_entries",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("entry_key", sa.String(256), nullable=False),
        sa.Column("entry_value", postgresql.JSONB, nullable=True),
        sa.Column("written_by", sa.String(128), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("written_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_run_blackboard_entries_run_id", "run_blackboard_entries", ["run_id"], unique=False, if_not_exists=True)

    op.create_table(
        "run_evaluations",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("level", sa.String(8), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("quality_score", sa.Float(), nullable=False),
        sa.Column("dimensions", postgresql.JSONB, nullable=False),
        sa.Column("notes", postgresql.JSONB, nullable=False),
        sa.Column("judge_mode", sa.String(64), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_run_evaluations_run_id", "run_evaluations", ["run_id"], unique=False, if_not_exists=True)

    op.create_table(
        "run_webhook_deliveries",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("subscription_id", sa.String(64), nullable=False),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("payload_json", postgresql.JSONB, nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("response_code", sa.Integer(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_run_webhook_deliveries_event_type", "run_webhook_deliveries", ["event_type"], unique=False, if_not_exists=True)
    op.create_index("ix_run_webhook_deliveries_status", "run_webhook_deliveries", ["status"], unique=False, if_not_exists=True)
    op.create_index("ix_run_webhook_deliveries_run_id", "run_webhook_deliveries", ["run_id"], unique=False, if_not_exists=True)
    op.create_index("ix_run_webhook_deliveries_subscription_id", "run_webhook_deliveries", ["subscription_id"], unique=False, if_not_exists=True)

    op.create_table(
        "run_webhook_subscriptions",
        sa.Column("id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("event_types", postgresql.JSONB, nullable=False),
        sa.Column("url", sa.String(512), nullable=False),
        sa.Column("secret", sa.String(256), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_run_webhook_subscriptions_uid", "run_webhook_subscriptions", ["uid"], unique=False, if_not_exists=True)

    op.create_table(
        "sandbox_command_history",
        sa.Column("id", sa.Integer(), nullable=False, primary_key=True),
        sa.Column("session_id", sa.String(64), nullable=False),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("command", sa.Text(), nullable=False),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("stdout", sa.Text(), nullable=True),
        sa.Column("stderr", sa.Text(), nullable=True),
        sa.Column("execution_time_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_sandbox_command_history_created_at", "sandbox_command_history", ["created_at"], unique=False, if_not_exists=True)
    op.create_index("ix_sandbox_command_history_tenant_id", "sandbox_command_history", ["tenant_id"], unique=False, if_not_exists=True)
    op.create_index("ix_sandbox_command_history_session_id", "sandbox_command_history", ["session_id"], unique=False, if_not_exists=True)

    op.create_table(
        "sandbox_sessions",
        sa.Column("session_id", sa.String(64), nullable=False, primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("uid", sa.String(128), nullable=True),
        sa.Column("thread_id", sa.String(128), nullable=True),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("workdir", sa.String(512), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("command_count", sa.Integer(), nullable=False),
        sa.Column("extra_metadata", postgresql.JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_sandbox_sessions_thread_id", "sandbox_sessions", ["thread_id"], unique=False, if_not_exists=True)
    op.create_index("ix_sandbox_sessions_tenant_id", "sandbox_sessions", ["tenant_id"], unique=False, if_not_exists=True)
    op.create_index("ix_sandbox_sessions_uid", "sandbox_sessions", ["uid"], unique=False, if_not_exists=True)

    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False, primary_key=True),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("username", sa.String(128), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_users_uid", "users", ["uid"], unique=True, if_not_exists=True)


def downgrade() -> None:
    op.drop_table("users", if_exists=True)
    op.drop_table("sandbox_sessions", if_exists=True)
    op.drop_table("sandbox_command_history", if_exists=True)
    op.drop_table("run_webhook_subscriptions", if_exists=True)
    op.drop_table("run_webhook_deliveries", if_exists=True)
    op.drop_table("run_evaluations", if_exists=True)
    op.drop_table("run_blackboard_entries", if_exists=True)
    op.drop_table("run_approval_requests", if_exists=True)
    op.drop_table("projects", if_exists=True)
    op.drop_table("messages", if_exists=True)
    op.drop_table("knowledge_reindex_tasks", if_exists=True)
    op.drop_table("knowledge_prompt_templates", if_exists=True)
    op.drop_table("knowledge_graph_relations", if_exists=True)
    op.drop_table("knowledge_graph_entities", if_exists=True)
    op.drop_table("knowledge_files", if_exists=True)
    op.drop_table("knowledge_evaluation_runs", if_exists=True)
    op.drop_table("knowledge_chunks", if_exists=True)
    op.drop_table("knowledge_chunk_versions", if_exists=True)
    op.drop_table("knowledge_benchmarks", if_exists=True)
    op.drop_table("knowledge_base_acls", if_exists=True)
    op.drop_table("conversations", if_exists=True)
    op.drop_table("agent_skills", if_exists=True)
    op.drop_table("agent_runs", if_exists=True)
    op.drop_table("agent_run_steps", if_exists=True)
    op.drop_table("agent_market_stats", if_exists=True)
    op.drop_table("agent_manifests", if_exists=True)
    op.drop_table("agent_checkpoints", if_exists=True)
    op.drop_table("a2a_tasks", if_exists=True)
