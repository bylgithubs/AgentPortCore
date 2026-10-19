import { test, expect } from '@playwright/test';

test.describe('Product A - Chat Page', () => {
  test('loads chat page', async ({ page }) => {
    await page.goto('/');
    await expect(page).toHaveTitle(/AgentMesh|Product A/);
  });

  test('health API available', async ({ request }) => {
    const resp = await request.get('http://127.0.0.1:5050/health');
    expect(resp.ok()).toBeTruthy();
    const data = await resp.json();
    expect(data.status).toBe('ok');
  });

  test('lists available engines', async ({ request }) => {
    const resp = await request.get('http://127.0.0.1:8080/api/v1/engines');
    expect(resp.ok()).toBeTruthy();
  });
});