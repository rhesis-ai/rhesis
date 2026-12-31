import fs from 'fs';
import path from 'path';
import { test as setup, expect } from '@playwright/test';

const AUTH = path.join(__dirname, '..', 'out', 'state', 'auth.json');

// Quick Start login, onboarding dismissed, terms accepted (the same calls as apps/frontend/tests/e2e).
setup('authenticate via Quick Start', async ({ page }) => {
  await page.goto('/');
  await page.waitForURL('**/architect', { timeout: 90_000 });
  await expect(page).toHaveURL(/\/architect/);
  await page.evaluate(async () => {
    localStorage.setItem('rhesis_onboarding_progress', JSON.stringify({ dismissed: true }));
    await fetch('/api/backend/users/settings', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ onboarding: { dismissed: true } }),
    });
  });
  const session = await (await page.request.get('/api/auth/session')).json();
  if (session?.session_token) {
    await page.request.post('/api/v1/auth/accept-terms', {
      headers: { Authorization: `Bearer ${session.session_token}`, 'Content-Type': 'application/json' },
    });
  }
  await fs.promises.mkdir(path.dirname(AUTH), { recursive: true });
  await page.context().storageState({ path: AUTH });
});
