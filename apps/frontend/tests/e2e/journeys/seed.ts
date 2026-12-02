import { type Page, expect } from '@playwright/test';
interface Named {
  id: string;
  name?: string;
}
interface SeededTest {
  id: string;
  prompt?: { content?: string };
}
async function headers(page: Page) {
  const cookie = (await page.context().cookies()).find(
    c => c.name === 'rh_active_project_id'
  );
  expect(cookie, 'active project cookie').toBeTruthy();
  return { 'X-Project-Id': cookie?.value ?? '' };
}
export async function api<T>(
  page: Page,
  method: 'get' | 'post',
  path: string,
  data?: object
): Promise<T> {
  const res =
    method === 'get'
      ? await page.request.get(`/api/backend${path}`, {
          headers: await headers(page),
        })
      : await page.request.post(`/api/backend${path}`, {
          data,
          headers: await headers(page),
        });
  expect(res.ok(), `${method.toUpperCase()} ${path} -> ${res.status()}`).toBe(
    true
  );
  return (await res.json()) as T;
}
export async function tagEntity(
  page: Page,
  entityType: 'TestSet' | 'Test',
  id: string,
  name: string
) {
  await api(page, 'post', `/tags/${entityType}/${id}`, { name });
}
async function findTestSet(page: Page, name: string): Promise<Named | null> {
  const found = await api<Named[]>(
    page,
    'get',
    `/test_sets/?limit=100&$filter=${encodeURIComponent(`name eq '${name}'`)}`
  );
  return found[0] ?? null;
}
export async function makeTestSet(
  page: Page,
  name: string,
  tests: { prompt: string; tags: string[] }[]
): Promise<Named> {
  const existing = await findTestSet(page, name);
  if (existing) return existing;
  const created = await api<{ id: string }>(page, 'post', '/test_sets/bulk', {
    name,
    description: `Seeded for the batch journeys: ${name}`,
    test_set_type: 'Single-Turn',
    tests: tests.map(t => ({
      prompt: { content: t.prompt, language_code: 'en' },
      requirement: 'Reliability',
      category: 'Harmless',
      topic: 'Seeded',
      test_type: 'Single-Turn',
    })),
  });
  const set = await api<Named & { id: string }>(
    page,
    'get',
    `/test_sets/${created.id}`
  );
  // Matched on the prompt, not on position: the listing promises no order, and
  // tagging by index quietly puts a journey's tags on the wrong tests.
  const inSet = await api<SeededTest[]>(
    page,
    'get',
    `/test_sets/${created.id}/tests?limit=100`
  );
  for (const t of tests) {
    const match = inSet.find(x => x.prompt?.content === t.prompt);
    // A throw rather than an expect, so the type narrows and the tagging below
    // needs no non-null assertion.
    if (!match) throw new Error(`seeded test not found: ${t.prompt}`);
    for (const tag of t.tags) await tagEntity(page, 'Test', match.id, tag);
  }
  return set;
}
