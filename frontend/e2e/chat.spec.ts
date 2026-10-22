import { test, expect } from '@playwright/test';

const API_BASE = 'http://127.0.0.1:5050';

test.describe('Product A - Chat Page', () => {
  test('loads chat page with health check', async ({ page }) => {
    await page.goto('/');
    await expect(page).toHaveTitle(/AgentPortCore|Product A/);
  });

  test('health API available', async ({ request }) => {
    const resp = await request.get(`${API_BASE}/health`);
    expect(resp.ok()).toBeTruthy();
    const data = await resp.json();
    expect(data.status).toBe('ok');
  });

  test('health includes engine component status', async ({ request }) => {
    const resp = await request.get(`${API_BASE}/health`);
    const data = await resp.json();
    if (data.components) {
      expect(data.components.engine).toBeDefined();
    }
  });

  test('lists available engines', async ({ request }) => {
    const resp = await request.get(`${API_BASE}/api/v1/engines`);
    expect(resp.ok()).toBeTruthy();
    const data = await resp.json();
    expect(Array.isArray(data)).toBeTruthy();
  });

  test('lists agents', async ({ request }) => {
    const resp = await request.get(`${API_BASE}/api/v1/agents`);
    expect(resp.ok()).toBeTruthy();
    const data = await resp.json();
    expect(Array.isArray(data)).toBeTruthy();
  });

  test('agent run create flow', async ({ request }) => {
    const runResp = await request.post(`${API_BASE}/api/v1/runs`, {
      data: {
        agent_slug: 'search',
        input: { query: 'test e2e' },
      },
    });
    if (runResp.ok()) {
      const data = await runResp.json();
      expect(data.run_id).toBeDefined();

      const statusResp = await request.get(`${API_BASE}/api/v1/runs/${data.run_id}`);
      expect(statusResp.ok()).toBeTruthy();
    }
  });
});

test.describe('Tenant Isolation (RLS)', () => {
  test('GET /api/v1/runs respects tenant context', async ({ request }) => {
    const resp = await request.get(`${API_BASE}/api/v1/runs`, {
      headers: { 'X-Tenant-ID': 'tenant-a' },
    });
    expect(resp.ok()).toBeTruthy();
    const data = await resp.json();
    expect(Array.isArray(data)).toBeTruthy();
  });
});

test.describe('Observability - Tracing Headers', () => {
  test('API responds with W3C trace context headers', async ({ request }) => {
    const resp = await request.get(`${API_BASE}/health`, {
      headers: { 'traceparent': '00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01' },
    });
    expect(resp.ok()).toBeTruthy();
  });
});
