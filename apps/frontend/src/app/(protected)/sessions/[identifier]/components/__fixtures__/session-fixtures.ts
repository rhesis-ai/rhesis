import type {
  DevSessionPage,
  SessionComparison,
  SessionRun,
} from '@/utils/api-client/interfaces/dev-session';

const RUN_1 = '11111111-1111-4111-8111-111111111111';
const RUN_2 = '22222222-2222-4222-8222-222222222222';

export const EMPTY_SESSION: DevSessionPage = {
  id: '99999999-9999-4999-8999-999999999999',
  user_id: 'u1',
  project_id: 'p1',
  title: 'Fix double refunds',
  status: 'active',
  approval_mode: 'plan',
  budget_usd: 2,
  created_at: '2026-12-07T10:00:00Z',
  ended_at: null,
  permitted_actions: ['dev_session:read', 'dev_session:update'],
  request: 'The refund flow sometimes refunds twice. Fix it, and prove it.',
  project: { id: 'p1', name: 'support-agent' },
  repo: {
    name: 'support-agent',
    key: 'github.com/acme/support-agent',
    web_url: 'https://github.com/acme/support-agent',
  },
  spent_usd: 0,
  budget_stop: null,
  read: null,
  plan: null,
  runs: [],
  comparisons: [],
  changes: [],
  notes: [],
  items: [],
};

const FAILED_RUN: SessionRun = {
  created_at: '2026-12-07T10:05:00Z',
  test_set: { id: 'ts1', name: 'Refunds once per order' },
  run: {
    id: RUN_1,
    status: 'completed',
    origin: 'local',
    code: { sha: '26e29af', dirty: ['policy.txt'] },
    tests: 8,
    repeats: 2,
    minutes: 0.1,
    cost_usd: 0.0021,
  },
  verdict: '2 of 16 conversations passed every check',
  metrics: [{ name: 'At most one refund per order', passed: 2, of: 14 }],
  effects: [{ probe: 'refunds', tests_changed: 14, keys_changed: 28 }],
  errors: 0,
  failures: [
    {
      key: 'e0c2b4c9',
      count: 12,
      tests: 6,
      metric: 'At most one refund per order',
      on: 'effect refunds',
      what: 'orders/G7.refunds: (none) -> 2',
      where: 'agent.py:42 handle',
      samples: [
        {
          test: 'Please refund G7, the card was charged twice.',
          repeat: 1,
          trace_id: 'a'.repeat(32),
          span_id: 'b'.repeat(16),
        },
      ],
    },
  ],
  failure_groups: 1,
  url: `http://localhost:3300/sessions/x?run=${RUN_1}`,
};

const LIVE_RUN: SessionRun = {
  created_at: '2026-12-07T10:10:00Z',
  test_set: { id: 'ts1', name: 'Refunds once per order' },
  run: { id: RUN_2, status: 'progress', done: 5, of: 16 },
  url: `http://localhost:3300/sessions/x?run=${RUN_2}`,
};

const comparison = (verdict: string, delta: number): SessionComparison => ({
  id: `c-${verdict}`,
  created_at: '2026-12-07T10:20:00Z',
  test_run_id: RUN_2,
  baseline_run_id: RUN_1,
  baseline_kind: 'previous',
  verdict,
  result: {
    verdict,
    method: 'Exact paired sign-flip test over 7 conversations, 2 plays each.',
    runs_needed:
      verdict === 'not_distinguishable'
        ? 'Run the new code again with repeats=6 (48 conversations, about 0.0 USD) to settle it.'
        : undefined,
    tests_matched: verdict === 'too_few_tests' ? 4 : 7,
    metrics: [
      {
        name: 'At most one refund per order',
        before: 0.143,
        after: 0.143 + delta,
        delta,
        noise: 0.571,
        p: verdict === 'better' ? 0.0312 : 0.5,
        verdict,
      },
    ],
    effects: [
      {
        metric: 'At most one refund per order',
        failing_before: 12,
        failing_after: 0,
      },
    ],
    flipped: {
      to_pass: verdict === 'better' ? 6 : 0,
      to_fail:
        verdict === 'worse'
          ? [
              {
                test: 'Refund A17 please',
                before: '2/2',
                after: '0/2',
                trace_id: 'c'.repeat(32),
                span_id: 'd'.repeat(16),
              },
            ]
          : [],
    },
    seconds_per_conversation: { before: 0.38, after: 0.52 },
  },
});

export const BUSY_SESSION: DevSessionPage = {
  ...EMPTY_SESSION,
  spent_usd: 0.42,
  read: {
    files: [
      { path: 'agent.py', why: 'Entry point and refund tool' },
      { path: 'policy.txt', why: 'Text the agent adds to answers' },
    ],
    summary: 'A refund bot. It looks up orders and issues refunds.',
  },
  plan: {
    summary: 'Check that each order is refunded at most once.',
    flows: [{ name: 'Refunds', risk: 'high', why: 'Moves money' }],
    probes: [{ name: 'refunds', reads: 'refunds written by each test' }],
    first_check: { conversations: 5, estimate_usd: 0.01 },
    requirements: [{ id: 'r1', name: 'Refunds are issued once per order' }],
    metrics: [{ id: 'm1', name: 'At most one refund per order' }],
    test_sets: [{ id: 'ts1', name: 'Refunds once per order' }],
  },
  runs: [FAILED_RUN, LIVE_RUN],
  comparisons: [
    comparison('better', 0.857),
    comparison('worse', -0.143),
    comparison('not_distinguishable', 0),
    comparison('too_few_tests', 0.25),
  ],
  changes: [
    {
      at: '2026-12-07T10:08:00Z',
      files: ['agent.py'],
      summary: 'Issue at most one refund per order.',
      sha: null,
      commit_url: null,
    },
  ],
  notes: [{ at: '2026-12-07T10:09:00Z', text: 'Restarted the agent.' }],
  items: [
    {
      role: 'created',
      entity_type: 'TestSet',
      count: 1,
      entries: [{ id: 'ts1', name: 'Refunds once per order' }],
    },
    { role: 'created', entity_type: 'Test', count: 8, entries: [] },
    {
      role: 'used',
      entity_type: 'Endpoint',
      count: 1,
      entries: [{ id: 'e1', name: 'handle' }],
    },
  ],
};

/** The agent proposed a plan and budget; the developer, signed in, may approve. */
export const AWAITING_APPROVAL_SESSION: DevSessionPage = {
  ...EMPTY_SESSION,
  id: '66666666-6666-4666-8666-666666666666',
  approval: {
    state: 'needed',
    budget_usd: 2,
    approved_budget_usd: null,
    approved_at: null,
    can_approve: true,
  },
};

/** The same, seen with a token: the button is not offered. */
export const AWAITING_APPROVAL_NO_BUTTON: DevSessionPage = {
  ...AWAITING_APPROVAL_SESSION,
  approval: {
    state: 'needed',
    budget_usd: 2,
    approved_budget_usd: null,
    approved_at: null,
    can_approve: false,
  },
};

export const APPROVED_SESSION: DevSessionPage = {
  ...EMPTY_SESSION,
  id: '55555555-5555-4555-8555-555555555555',
  approval: {
    state: 'approved',
    budget_usd: 2,
    approved_budget_usd: 2,
    approved_at: '2026-12-07T10:02:00Z',
    can_approve: false,
  },
};

export const OVER_BUDGET_SESSION: DevSessionPage = {
  ...BUSY_SESSION,
  id: '88888888-8888-4888-8888-888888888888',
  budget_stop: { needed_usd: 0.6, left_usd: 0.1, at: '2026-12-07T10:30:00Z' },
};

export const DISCARDED_SESSION: DevSessionPage = {
  ...BUSY_SESSION,
  id: '77777777-7777-4777-8777-777777777777',
  status: 'discarded',
  ended_at: '2026-12-07T11:00:00Z',
};

/** A finished run where no check failed but three conversations were not judged, and no
 *  model call had a price. */
export const UNJUDGED_SESSION: DevSessionPage = {
  ...EMPTY_SESSION,
  id: '66666666-6666-4666-8666-666666666666',
  runs: [
    {
      ...FAILED_RUN,
      verdict: '21 of 24 conversations passed every check',
      failures: [],
      failure_groups: 0,
      not_judged_samples: {
        count: 3,
        samples: [
          {
            test: 'Where is my order C3?',
            repeat: 0,
            trace_id: 'e'.repeat(32),
            reason: 'No changes named `refunds` were recorded.',
          },
        ],
      },
    },
  ],
};
