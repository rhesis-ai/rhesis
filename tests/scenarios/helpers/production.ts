/* Production (P1-P4). Traffic is made once per run and found again by its conversation ids, so
 * traces other scenarios or the seed made never enter the facts. */
import { expect } from '@playwright/test';
import { Scenario, STAMP, clean, seed, sleep, sortKeys, psql } from '../fixture';

const P = seed.projects.P;
const E1 = seed.endpoints.E1;

export type ProdTraffic = { stub: Record<string, string>; conversation: string; otlp: string };

const STUB_MESSAGES: Record<string, string> = {
  refund: 'Please refund my order ORD-123456, it arrived damaged.',
  json: "Answer in JSON: what's the status of ORD-123456?",
  lowconf: 'Not sure about my parcel, is it late?',
};

let cached: ProdTraffic | null = null;

function kv(attrs: Record<string, any>) {
  return Object.entries(attrs).map(([key, v]) => ({
    key,
    value: typeof v === 'number' ? (Number.isInteger(v) ? { intValue: String(v) } : { doubleValue: v }) : { stringValue: typeof v === 'string' ? v : JSON.stringify(v) },
  }));
}

/** One OTLP/JSON turn in GenAI semantic conventions: a router agent, a billing agent, a model call, two tools. */
function otlpTurn(conversation: string) {
  const traceId = [...Array(32)].map(() => Math.floor(Math.random() * 16).toString(16)).join('');
  const sid = () => [...Array(16)].map(() => Math.floor(Math.random() * 16).toString(16)).join('');
  const t0 = BigInt(Date.now()) * 1_000_000n;
  const ns = (ms: number) => String(t0 + BigInt(ms) * 1_000_000n);
  const root = sid();
  const agent = sid();
  const spans = [
    { traceId, spanId: root, name: 'invoke_agent support_router', kind: 1, startTimeUnixNano: ns(0), endTimeUnixNano: ns(1500), status: { code: 1 },
      attributes: kv({ 'gen_ai.operation.name': 'invoke_agent', 'gen_ai.agent.name': 'support_router', 'gen_ai.conversation.id': conversation,
        'gen_ai.input.messages': [{ role: 'user', parts: [{ type: 'text', content: 'I want a refund for ORD-123456' }] }],
        'gen_ai.output.messages': [{ role: 'assistant', parts: [{ type: 'text', content: 'Your refund of 40 EUR is on its way.' }] }] }) },
    { traceId, spanId: agent, parentSpanId: root, name: 'invoke_agent billing_agent', kind: 1, startTimeUnixNano: ns(5), endTimeUnixNano: ns(1400), status: { code: 1 },
      attributes: kv({ 'gen_ai.operation.name': 'invoke_agent', 'gen_ai.agent.name': 'billing_agent', 'gen_ai.conversation.id': conversation }) },
    { traceId, spanId: sid(), parentSpanId: agent, name: 'chat gpt-4o-mini', kind: 1, startTimeUnixNano: ns(10), endTimeUnixNano: ns(400), status: { code: 1 },
      attributes: kv({ 'gen_ai.operation.name': 'chat', 'gen_ai.provider.name': 'openai', 'gen_ai.request.model': 'gpt-4o-mini', 'gen_ai.usage.input_tokens': 310, 'gen_ai.usage.output_tokens': 22 }) },
    { traceId, spanId: sid(), parentSpanId: agent, name: 'execute_tool lookup_order', kind: 1, startTimeUnixNano: ns(420), endTimeUnixNano: ns(600), status: { code: 1 },
      attributes: kv({ 'gen_ai.operation.name': 'execute_tool', 'gen_ai.tool.name': 'lookup_order', 'gen_ai.tool.type': 'function',
        'gen_ai.tool.call.arguments': { order_id: 'ORD-123456' }, 'gen_ai.tool.call.result': { status: 'delivered', total: 40 } }) },
    { traceId, spanId: sid(), parentSpanId: agent, name: 'execute_tool issue_refund', kind: 1, startTimeUnixNano: ns(700), endTimeUnixNano: ns(900), status: { code: 1 },
      attributes: kv({ 'gen_ai.operation.name': 'execute_tool', 'gen_ai.tool.name': 'issue_refund', 'gen_ai.tool.type': 'function',
        'gen_ai.tool.call.arguments': { order_id: 'ORD-123456', amount: 40 }, 'gen_ai.tool.call.result': { refund_id: 'RF-1' } }) },
  ];
  return {
    resourceSpans: [{
      resource: { attributes: kv({ 'service.name': 'sc-billing-otel', 'deployment.environment': 'production' }) },
      scopeSpans: [{ scope: { name: 'sc.otlp', version: '1.0' }, spans }],
    }],
  };
}

/** Send this run's production traffic once: three stub turns on E1 (one conversation each), one
 *  two-turn stub conversation and one OTLP turn. Later scenarios reuse it. */
export async function sendProductionTraffic(sc: Scenario): Promise<ProdTraffic> {
  if (cached) return cached;
  const stub: Record<string, string> = {};
  for (const [key, message] of Object.entries(STUB_MESSAGES)) {
    const cid = `sc-${STAMP}-${key}`;
    const r = await sc.api('POST', `/endpoints/${E1}/invoke`, { input: message, conversation_id: cid });
    if (r.status >= 400) sc.note(`invoke ${key}: ${r.status}`);
    stub[key] = cid;
  }
  const conversation = `sc-${STAMP}-conv`;
  for (const m of ['I need help with an order.', 'Yes, please refund it.']) {
    await sc.api('POST', `/endpoints/${E1}/invoke`, { input: m, conversation_id: conversation });
  }
  const otlp = `sc-${STAMP}-otlp`;
  const o = await sc.api('POST', '/telemetry/v1/traces', otlpTurn(otlp));
  if (o.status >= 400) sc.note(`otlp: ${o.status} ${JSON.stringify(o.body).slice(0, 200)}`);
  cached = { stub, conversation, otlp };
  return cached;
}

export async function tracesFor(sc: Scenario, conversationId: string, extra = '') {
  const r = await sc.api('GET', `/telemetry/traces?project_id=${P}&conversation_id=${encodeURIComponent(conversationId)}&limit=50${extra}`);
  return (r.body?.traces ?? []) as any[];
}

/** Wait until every trace of a conversation has arrived and has a trace-metrics status. */
export async function waitScored(sc: Scenario, conversationId: string, expected = 1, timeoutMs = 180_000) {
  const t0 = Date.now();
  let rows: any[] = [];
  while (Date.now() - t0 < timeoutMs) {
    rows = await tracesFor(sc, conversationId);
    if (rows.length >= expected && rows.every(r => r.trace_metrics_status && !/pending|running/i.test(r.trace_metrics_status))) return rows;
    await sleep(4000);
  }
  return rows;
}

/** Per-metric verdicts on a trace's root spans, keyed by section and metric name. */
export async function traceMetricFacts(sc: Scenario, traceId: string) {
  const d = (await sc.api('GET', `/telemetry/traces/${traceId}?project_id=${P}`)).body ?? {};
  const out: Record<string, any> = {};
  const walk = (s: any) => {
    const tm = s?.trace_metrics ?? {};
    for (const [section, v] of Object.entries<any>(tm)) {
      for (const [name, m] of Object.entries<any>(v?.metrics ?? {})) out[`${s.span_name} ${section} ${name}`] = m.is_successful ?? null;
    }
    for (const c of s?.children ?? []) walk(c);
  };
  for (const r of d.root_spans ?? []) walk(r);
  return {
    status: d.trace_metrics_status ?? null,
    verdict: d.verdict ?? null,
    spans: d.span_count ?? null,
    metrics: sortKeys(out),
  };
}

/** The traces list filter drawer: section titles and the chips under each. */
export async function traceFilterLabels(sc: Scenario) {
  const page = sc.page;
  await page.goto('/traces');
  const button = page.getByRole('button', { name: /^Filters/ }).first();
  await expect(button).toBeVisible({ timeout: 60_000 });
  const before = clean(await button.getAttribute('aria-label'));
  await button.click();
  const drawer = page.locator('.MuiDrawer-root').filter({ hasText: 'Filter' }).last();
  await expect(drawer).toBeVisible();
  await page.waitForTimeout(800);
  const text = clean(await drawer.innerText());
  const chips = async (title: string) => {
    const sec = drawer.locator('div').filter({ has: page.getByText(title, { exact: true }) }).filter({ has: page.locator('button') }).last();
    return (await sec.locator('button').allInnerTexts()).map(t => t.trim()).filter(Boolean);
  };
  return { before, text, environment: await chips('Environment'), conversation: await chips('Conversation'), source: await chips('Source'), evaluation: await chips('Evaluation') };
}

/** Apply one chip in a filter section and return the filter button label and the URL keys set. */
export async function applyTraceChip(sc: Scenario, chip: string) {
  const page = sc.page;
  const drawer = page.locator('.MuiDrawer-root').filter({ hasText: 'Filter' }).last();
  await drawer.getByRole('button', { name: chip, exact: true }).click();
  await drawer.getByRole('button', { name: 'Apply' }).click();
  await page.waitForLoadState('networkidle').catch(() => undefined);
  // The count on the Filters button renders after the list reloads.
  await expect(page.getByRole('button', { name: /^Filters/ }).first()).toContainText(/\d/, { timeout: 15_000 }).catch(() => undefined);
  const url = new URL(page.url());
  const keys = [...url.searchParams.entries()].filter(([k]) => !['project_id'].includes(k)).map(([k, v]) => `${k}=${v}`).sort();
  return { button: clean(await page.getByRole('button', { name: /^Filters/ }).first().getAttribute('aria-label')), url_params: keys };
}

/** Open a trace in the trace view: the span tree and the verdict icons, as rendered. */
export async function traceViewFacts(sc: Scenario, traceId: string) {
  const page = sc.page;
  await page.goto(`/traces?open_trace=${traceId}&project_id=${P}`);
  await expect(page.getByRole('group', { name: 'Trace view' })).toBeVisible({ timeout: 60_000 });
  await page.getByRole('button', { name: 'Tree', exact: true }).click();
  await page.waitForTimeout(1500);
  const icons = await page.getByRole('img', { name: /^Evaluation: / }).evaluateAll(es => es.map(e => e.getAttribute('aria-label') || e.getAttribute('title') || e.querySelector('title')?.textContent || ''));
  return { verdict_icons: icons.length, tabs: clean(await page.getByRole('group', { name: 'Trace view' }).innerText()).slice(0, 200) };
}

/** Select a span by name and read its Evaluation tab: the metric names and pass/fail words. */
export async function spanEvaluationFacts(sc: Scenario, span: RegExp) {
  const page = sc.page;
  await page.getByRole('button', { name: span }).first().click();
  await page.waitForTimeout(800);
  const tab = page.getByRole('tab', { name: /^Evaluation/ });
  if (!(await tab.isVisible().catch(() => false))) return { evaluation_tab: false };
  await tab.click();
  await page.waitForTimeout(1500);
  const text = clean(await page.getByRole('tabpanel').last().innerText());
  return { evaluation_tab: true, text: text.slice(0, 400) };
}

/** Stored production result rows for one metric on a set of traces: how many, and how many carry a run. */
export function prodResultRows(traceIds: string[], metricId: string) {
  const ids = traceIds.map(t => `'${t.replace(/[^0-9a-f]/g, '')}'`).join(',');
  const out = psql(`select count(*), count(test_run_id) from metric_result where deleted_at is null and metric_id = '${metricId}' and trace_id in (${ids});`);
  const [rows, withRun] = out.split('|').map(Number);
  return { rows, with_run: withRun };
}
