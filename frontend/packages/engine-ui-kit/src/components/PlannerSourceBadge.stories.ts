import type { Meta, StoryObj } from '@storybook/vue3-vite';
import PlannerSourceBadge from './PlannerSourceBadge.vue';

const meta: Meta<typeof PlannerSourceBadge> = {
  title: 'Phase 6 Planner/PlannerSourceBadge',
  component: PlannerSourceBadge,
  tags: ['autodocs'],
  argTypes: {
    source: {
      control: 'select',
      options: ['planner_agent', 'native_planner', 'baseline_adaptation', 'baseline', 'human', 'replanner', 'unknown'],
    },
  },
};

export default meta;
type Story = StoryObj<typeof PlannerSourceBadge>;

export const NativePlannerAgent: Story = { args: { source: 'planner_agent' } };
export const BaselineAdaptation: Story = { args: { source: 'baseline_adaptation' } };
export const Replanner: Story = { args: { source: 'replanner' } };
export const UnknownSource: Story = { args: { source: 'custom_other' } };