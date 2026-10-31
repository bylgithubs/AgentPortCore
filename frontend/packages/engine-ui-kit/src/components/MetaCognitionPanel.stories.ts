import type { Meta, StoryObj } from '@storybook/vue3-vite';
import MetaCognitionPanel from './MetaCognitionPanel.vue';

const sampleResults = [
  { wave: 1, action: 'continue' as const, confidence: 0.88, reason: 'Wave 1 执行正常, 质量达标', qualityScore: 0.82, adaptationNeeded: false },
  { wave: 2, action: 'adjust' as const, confidence: 0.65, reason: 'Wave 2 质量下降, 建议增加 prompt 检查', qualityScore: 0.58, adaptationNeeded: true },
  { wave: 3, action: 'pause' as const, confidence: 0.45, reason: '连续条件分支失败, 暂停检查链路', qualityScore: 0.40, adaptationNeeded: true },
];

const meta: Meta<typeof MetaCognitionPanel> = {
  title: 'Phase 9 MetaCognition/MetaCognitionPanel',
  component: MetaCognitionPanel,
  tags: ['autodocs'],
};

export default meta;
type Story = StoryObj<typeof MetaCognitionPanel>;

export const SampleSession: Story = { args: { results: sampleResults, showHistory: true } };
export const EmptySession: Story = { args: { results: [], showHistory: false } };