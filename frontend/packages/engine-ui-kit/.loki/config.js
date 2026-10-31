import type { LokiConfig } from 'loki/config';

const config: LokiConfig = {
  configFiles: ['.storybook/main.ts'],
  storiesFilter: '**/*.stories.@(ts|tsx|js|jsx|mdx)',
  chromeFlags: ['--no-sandbox', '--disable-setuid-sandbox', '--headless=new'],
  diffingEngine: 'pixelmatch',
  pixelmatch: {
    tolerance: 0.05,
    threshold: 0.1,
  },
  target: 'chrome.latest',
  concurrency: 4,
  verboseRenderer: false,
};

export default config;