"""add plans and plan_steps tables

Revision ID: k1l2m3n4o5p6
Revises: j0k1l2m3n4o5
Create Date: 2026-10-21 10:00:00.000000

结构化持久化 PlanEntity — 支持按 status / complexity_level / agent / wave 查询。
之前走 LangGraph CheckpointSaver metadata，现在同时有独立关系表，方便运维查询。
"""

from __future__ import annotations

revision = "k1l2m3n4o5p6"
down_revision = "j0k1l2m3n4o5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    op.create_table(
        "plans",
        sa.Column("plan_id", sa.String(128), primary_key=True),
        sa.Column("tenant_id", sa.String(64), index=True, nullable=False, server_default="default"),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "executing",
                "paused",
                "completed",
                "failed",
                "interrupted",
                name="plan_status_enum",
            ),
            nullable=False,
            server_default="pending",
            index=True,
        ),
        sa.Column("plan_type", sa.String(64), server_default="langgraph_wave_parallel"),
        sa.Column("complexity_level", sa.String(16), server_default="L2", index=True),
        sa.Column("verify_step_id", sa.String(128)),
        sa.Column("waves", sa.JSON, server_default=sa.text("'[]'::json")),
        sa.Column("metadata", sa.JSON, server_default=sa.text("'{}'::json")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()),
    )

    op.create_table(
        "plan_steps",
        sa.Column("step_id", sa.String(128), nullable=False),
        sa.Column(
            "plan_id", sa.String(128), sa.ForeignKey("plans.plan_id", ondelete="CASCADE"), nullable=False, index=True
        ),
        sa.Column("tenant_id", sa.String(64), index=True, nullable=False, server_default="default"),
        sa.Column("agent", sa.String(128), index=True),
        sa.Column("description", sa.Text),
        sa.Column("action", sa.Text),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "running",
                "completed",
                "failed",
                "skipped",
                "paused",
                name="step_status_enum",
            ),
            nullable=False,
            server_default="pending",
            index=True,
        ),
        sa.Column("depends_on", sa.JSON, server_default=sa.text("'[]'::json")),
        sa.Column("wave", sa.Integer, server_default="0", index=True),
        sa.Column("result", sa.JSON),
        sa.Column("error", sa.Text),
        sa.Column("latency_ms", sa.Float),
        sa.Column("metadata", sa.JSON, server_default=sa.text("'{}'::json")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()),
        sa.PrimaryKeyConstraint("plan_id", "step_id"),
    )

    op.create_index("ix_plans_tenant_status", "plans", ["tenant_id", "status"])
    op.create_index("ix_plan_steps_plan_wave", "plan_steps", ["plan_id", "wave"])
    op.create_index("ix_plan_steps_plan_status", "plan_steps", ["plan_id", "status"])


def downgrade() -> None:
    from alembic import op

    op.drop_index("ix_plan_steps_plan_status", table_name="plan_steps")
    op.drop_index("ix_plan_steps_plan_wave", table_name="plan_steps")
    op.drop_index("ix_plans_tenant_status", table_name="plans")
    op.drop_table("plan_steps")
    op.drop_table("plans")

    import sqlalchemy as sa

    sa.Enum(name="step_status_enum").drop(op.get_bind(), checkfirst=True)
    sa.Enum(name="plan_status_enum").drop(op.get_bind(), checkfirst=True)
