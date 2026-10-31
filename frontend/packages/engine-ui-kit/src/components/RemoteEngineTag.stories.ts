import type { Meta, StoryObj } from '@storybook/vue3-vite';
import RemoteEngineTag from './RemoteEngineTag.vue';

const meta: Meta<typeof RemoteEngineTag> = {
  title: 'Phase 10 Federation/RemoteEngineTag',
  component: RemoteEngineTag,
  tags: ['autodocs'],
  argTypes: {
    engineType: { control: 'select', options: ['remote', 'local', 'hybrid'] },
    latencyMs: { control: 'number' },
  },
};

export default meta;
type Story = StoryObj<typeof RemoteEngineTag>;

export const RemoteEngineLowLatency: Story = { args: { engineId: 'engine-us-east-1', engineType: 'remote', region: 'us-east-1', latencyMs: 62 } };
export const HybridEngineHighLatency: Story = { args: { engineId: 'engine-eu-west-1', engineType: 'hybrid', region: 'eu-west-1', latencyMs: 340 } };
export const LocalEngineNoLatency: Story = { args: { engineId: 'engine-local', engineType: 'local', region: null, latencyMs: null } };