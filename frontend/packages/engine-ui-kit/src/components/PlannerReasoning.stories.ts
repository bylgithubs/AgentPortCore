import type { Meta, StoryObj } from '@storybook/vue3-vite';
import PlannerReasoning from './PlannerReasoning.vue';

const LONG_TEXT = `用户查询"分析用户留存下降原因"。基于复杂度评估 L3，需要多阶段执行：
第一阶段：数据采集 — 调用 data_warehouse_agent 拉取近 90 天 DAU/MAU cohort 数据；
第二阶段：特征工程 — 调用 feature_agent 计算留存曲线、流失概率；
第三阶段：根因分析 — 调用 analysis_agent 做 Shapley value 归因；
第四阶段：报告生成 — 调用 report_agent 输出可视化报告。
PlanMemory baseline_similarity=0.82, 适用基线 plan_2026_09_retention_v3 做增量适配，新增漏斗漏斗分析节点。`;

const meta: Meta<typeof PlannerReasoning> = {
  title: 'Phase 6 Planner/PlannerReasoning',
  component: PlannerReasoning,
  tags: ['autodocs'],
};

export default meta;
type Story = StoryObj<typeof PlannerReasoning>;

export const Expanded: Story = { args: { reasoning: LONG_TEXT, source: 'planner_agent', complexityLevel: 'L3', compact: false } };
export const Compact: Story = { args: { reasoning: LONG_TEXT, compact: true } };
export const Empty: Story = { args: { reasoning: null } };