import type { Meta, StoryObj } from '@storybook/vue3-vite';
import ConditionLabel from './ConditionLabel.vue';

const meta: Meta<typeof ConditionLabel> = {
  title: 'Phase 7 Conditional/ConditionLabel',
  component: ConditionLabel,
  tags: ['autodocs'],
  argTypes: {
    branchType: { control: 'select', options: ['llm', 'expr', 'heuristic', 'fallback'] },
    confidence: { control: { type: 'range', min: 0, max: 1, step: 0.1 } },
  },
};

export default meta;
type Story = StoryObj<typeof ConditionLabel>;

export const LLMConditionHighConf: Story = { args: { branchType: 'llm', confidence: 0.92, conditionHint: '需要调用 search 补全缺失数据' } };
export const ExprCondition: Story = { args: { branchType: 'expr', confidence: 1, conditionHint: 'status_code == 200' } };
export const FallbackBranch: Story = { args: { branchType: 'fallback', confidence: 0.3, conditionHint: '主分支超时, 回退到简化路径' } };
export const UnknownType: Story = { args: { branchType: null, confidence: undefined } };