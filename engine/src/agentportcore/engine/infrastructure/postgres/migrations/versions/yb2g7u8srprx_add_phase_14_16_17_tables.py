"""Phase 14/16/17: CausalGraph, CircuitState, DeltaCheckpoint 三张表.

Revision ID: yb2g7u8srprx
Revises: w1x2y3z4a5b6_add_plan_memory_entries
Create Date: 2026-10-31 21:00:00.000000

三张表:
1. causal_edges — Phase 16: CausalGraph 扩展边 (向下兼容 DagPlan)
2. federation_circuit_states — Phase 14: Agent 粒度熔断状态持久化
3. checkpoint_deltas — Phase 17: Delta Checkpoint (Temporal 风格增量存储)
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "yb2g7u8srprx"
down_revision = "w1x2y3z4a5b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── 1. causal_edges (Phase 16) ──
    op.create_table(
        "causal_edges",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("dag_plan_id", sa.String(64), nullable=False, index=True),
        sa.Column("from_node_id", sa.String(128), nullable=False),
        sa.Column("to_node_id", sa.String(128), nullable=False),
        sa.Column("edge_type", sa.String(24), nullable=False),
        sa.Column("condition_expr", sa.Text(), nullable=True),
        sa.Column("max_loops", sa.Integer(), nullable=True, server_default="2"),
        sa.Column("loop_count", sa.Integer(), nullable=True, server_default="0"),
        sa.Column("graph_version", sa.Integer(), nullable=True, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_causal_edges_dag_plan", "causal_edges", ["dag_plan_id"])
    op.create_index("ix_causal_edges_type", "causal_edges", ["edge_type"])

    # ── 2. federation_circuit_states (Phase 14) ──
    op.create_table(
        "federation_circuit_states",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("engine_id", sa.String(128), nullable=False, index=True),
        sa.Column("agent_slug", sa.String(128), nullable=False, index=True),
        sa.Column("circuit_state", sa.String(16), nullable=False, server_default="CLOSED"),
        sa.Column("failure_count", sa.Integer(), nullable=True, server_default="0"),
        sa.Column("success_count", sa.Integer(), nullable=True, server_default="0"),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_failure_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("half_open_probe_count", sa.Integer(), nullable=True, server_default="0"),
        sa.Column("snapshot_json", sa.JSON(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now(), nullable=False),
        sa.UniqueConstraint("engine_id", "agent_slug", name="uq_fed_circuit_engine_agent"),
    )

    # ── 3. checkpoint_deltas (Phase 17) ──
    op.create_table(
        "checkpoint_deltas",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(64), nullable=False, index=True),
        sa.Column("iteration", sa.Integer(), nullable=False),
        sa.Column("node_status_changes", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("blackboard_delta_keys", sa.JSON(), nullable=True, server_default=sa.text("'[]'::jsonb")),
        sa.Column("replan_patch_applied", sa.Boolean(), nullable=True, server_default=sa.text("false")),
        sa.Column("replan_strategy", sa.String(32), nullable=True),
        sa.Column("supervisor_decision", sa.String(16), nullable=True),
        sa.Column("elapsed_ms_at_snapshot", sa.BigInteger(), nullable=True, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("run_id", "iteration", name="uq_checkpoint_delta_run_iteration"),
    )
    op.create_index("ix_checkpoint_deltas_run_created", "checkpoint_deltas", ["run_id", "created_at"])


def downgrade() -> None:
    op.drop_table("checkpoint_deltas")
    op.drop_table("federation_circuit_states")
    op.drop_index("ix_causal_edges_type", table_name="causal_edges")
    op.drop_index("ix_causal_edges_dag_plan", table_name="causal_edges")
    op.drop_table("causal_edges")
