"""v30_swarm_v20_seed_data — 填充 agent_prompts_v20 / tool_acl_v20 / parallel_groups_v20 种子数据.

v20_swarm_pg 迁移已创建三张表结构, 本迁移负责填充 7 个 Agent 的默认配置:
  - agent_prompts_v20: 7 个 Agent 的 system_prompt
  - tool_acl_v20: 7 个 Agent 的 block_tools / allow_tools
  - parallel_groups_v20: 2 个默认并行分组
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "a7b8c9d0e1f2"
down_revision: Union[str, None] = "f6a7b8c9d0e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    conn.execute(text("""
        INSERT INTO agent_prompts_v20 (agent_slug, system_prompt, swarm_enabled) VALUES
            ('chatbot', '你是 AgentPortCore 智能助手。严格按工具选择表执行，禁止用错工具。', TRUE),
            ('legal_reviewer', '你是法律合规审查 Agent。对输出进行法律合规性审查，标记潜在风险。', TRUE),
            ('risk_assessor', '你是风险评估 Agent。识别并量化任务风险，给出缓解建议。', TRUE),
            ('critic', '你是批判审查 Agent。对其他 Agent 的输出进行质量批判，指出不足。', TRUE),
            ('deep_researcher', '你是深度研究 Agent。对复杂问题进行多轮深度调研，给出结构化结论。', TRUE),
            ('subagent', '你是子 Agent。执行父 Agent 分派的具体子任务，返回简洁结果。', TRUE),
            ('deep_agent', '你是深度规划 Agent。对高复杂度任务进行自主规划与工具调用。', TRUE)
        ON CONFLICT (agent_slug) DO NOTHING
    """))

    conn.execute(text("""
        INSERT INTO tool_acl_v20 (agent_slug, block_tools, allow_tools) VALUES
            ('chatbot', '[]', '[]'),
            ('legal_reviewer', '["exec_shell","write_file"]', '[]'),
            ('risk_assessor', '["exec_shell"]', '[]'),
            ('critic', '["exec_shell","write_file","delete_file"]', '[]'),
            ('deep_researcher', '[]', '[]'),
            ('subagent', '["exec_shell"]', '[]'),
            ('deep_agent', '[]', '[]')
        ON CONFLICT (agent_slug) DO NOTHING
    """))

    conn.execute(text("""
        INSERT INTO parallel_groups_v20 (name, description, strategy, agent_slugs, tool_acl, enabled, priority) VALUES
            ('research_group', '深度研究 + 风险评估并行组', 'parallel',
             '["deep_researcher","risk_assessor"]', '{}', TRUE, 10),
            ('review_chain', '法律审查 → 批判审查串行链', 'sequential',
             '["legal_reviewer","critic"]', '{}', TRUE, 20)
        ON CONFLICT DO NOTHING
    """))


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("DELETE FROM parallel_groups_v20 WHERE name IN ('research_group','review_chain')"))
    conn.execute(text("DELETE FROM tool_acl_v20 WHERE agent_slug IN ('chatbot','legal_reviewer','risk_assessor','critic','deep_researcher','subagent','deep_agent')"))
    conn.execute(text("DELETE FROM agent_prompts_v20 WHERE agent_slug IN ('chatbot','legal_reviewer','risk_assessor','critic','deep_researcher','subagent','deep_agent')"))