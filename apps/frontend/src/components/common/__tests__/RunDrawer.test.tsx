import React from 'react';
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import '@testing-library/jest-dom';
import RunDrawer from '../RunDrawer';
import type { BaseDrawerProps } from '../BaseDrawer';
import { QuotaResource } from '@/constants/quota';
import type { UsageResourceItem } from '@/utils/api-client/usage-client';

/**
 * The quota gate (`canExecute` blocking on the resource's `ceiling`, not its
 * `limit`) uses `rerunTestRun` mode, which takes `endpointId`/`testSetId` as
 * props instead of through dropdowns. The section tests use `executeTestSet`,
 * the mode with every section, including "When".
 */

jest.mock('../BaseDrawer', () => ({
  __esModule: true,
  default: ({
    open,
    children,
    onSave,
    onBack,
    saveButtonText,
    saveDisabled,
    error,
    title,
    footerSummary,
  }: BaseDrawerProps) =>
    open ? (
      <div data-testid="base-drawer">
        <h2>{title}</h2>
        {error && <div role="alert">{error}</div>}
        {children}
        <p data-testid="footer-summary">{footerSummary}</p>
        {onBack && <button onClick={onBack}>Back</button>}
        <button onClick={onSave} disabled={saveDisabled}>
          {saveButtonText}
        </button>
      </div>
    ) : null,
}));

/** The preflight panel talks over the WebSocket; the tests drive it by hand. */
let preflightHandlers: Record<string, (msg: { payload: unknown }) => void> = {};
jest.mock('@/hooks/useWebSocket', () => ({
  useWebSocket: (options: {
    eventHandlers: Record<string, (msg: { payload: unknown }) => void>;
  }) => {
    preflightHandlers = options.eventHandlers;
    return { isConnected: true };
  },
}));

const mockRunPreflightChecks = jest.fn<
  Promise<unknown>,
  [{ correlation_id: string }]
>();
const mockExecuteBatchedTestRuns = jest.fn();
jest.mock('@/utils/test-run-batch', () => ({
  ...jest.requireActual('@/utils/test-run-batch'),
  executeBatchedTestRuns: (...args: unknown[]) =>
    mockExecuteBatchedTestRuns(...args),
}));

jest.mock('../ModelSelector', () => ({
  __esModule: true,
  default: () => <div data-testid="model-selector-stub" />,
}));

// One array for every render, as React Query gives: a fresh one each call
// re-runs the drawer's endpoint filter forever.
const mockEndpointsResult: {
  data: { id: string; name: string; project_id: string }[];
  isLoading: boolean;
} = { data: [], isLoading: false };
jest.mock('@/hooks/useEndpoints', () => ({
  useEndpoints: jest.fn(() => mockEndpointsResult),
}));

jest.mock('next-auth/react', () => ({
  useSession: jest.fn(() => ({ status: 'authenticated' })),
}));

jest.mock('../NotificationContext', () => ({
  useNotifications: jest.fn(() => ({ show: jest.fn(), close: jest.fn() })),
}));

jest.mock('@/contexts/UsageContext', () => ({
  useResourceUsage: jest.fn(),
  useUsage: jest.fn(() => ({
    resources: {},
    edition: 'community',
    loading: false,
    error: null,
  })),
}));

jest.mock('@/components/common/Can', () => ({
  useCan: () => true,
  useCanWithStatus: () => ({ allowed: true, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));

/** Tests in the drawer's test set; the gate asks for this many. */
let mockTestSetTestCount = 1;
const mockGetTestSetTests = jest.fn((_id?: string) =>
  Promise.resolve({
    data: [],
    pagination: { totalCount: mockTestSetTestCount },
  })
);

/** The tags on the drawer's test set's tests. */
let mockTestSetTestTags: { name: string; test_count: number }[] = [];
const mockGetTestSetTestTags = jest.fn((_id: string) =>
  Promise.resolve(mockTestSetTestTags)
);

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestSetsClient: () => ({
      getTestSetTests: mockGetTestSetTests,
      getTestSetTestTags: mockGetTestSetTestTags,
      getTestSet: jest.fn().mockResolvedValue({
        name: 'Safety checks',
        test_set_type: { type_value: 'single_turn' },
      }),
      getTestSetMetrics: jest.fn().mockResolvedValue([]),
      getLastTestRun: jest.fn().mockResolvedValue(null),
      getTestSets: jest.fn((params: { $filter?: string }) =>
        Promise.resolve({
          // A filter on ids is the drawer seeding its picker from the list's
          // selection, so answer with those very sets.
          data: params?.$filter?.includes('id eq')
            ? [...params.$filter.matchAll(/id eq '([^']+)'/g)].map(match => ({
                id: match[1],
                name: match[1] === 'ts-1' ? 'Safety checks' : 'Billing rules',
              }))
            : params?.$filter
              ? [
                  { id: 'ts-a', name: 'Billing' },
                  { id: 'ts-b', name: 'Claims' },
                ]
              : [],
          pagination: { totalCount: 0 },
        })
      ),
    }),
    getTestRunSchedulesClient: () => ({
      preview: jest.fn().mockResolvedValue({ repeats: 'Every day', next: [] }),
    }),
    getParametersClient: () => ({
      getExperiment: jest.fn().mockResolvedValue(null),
    }),
    getProjectsClient: () => ({
      getProjects: jest.fn().mockResolvedValue({ data: [] }),
    }),
    getTestRunsClient: () => ({}),
    getPreflightClient: () => ({
      runPreflightChecks: mockRunPreflightChecks,
    }),
    getTagsClient: () => ({
      getTags: jest.fn().mockResolvedValue([{ id: 'tag-1', name: 'nightly' }]),
    }),
  })),
}));

import { useResourceUsage } from '@/contexts/UsageContext';

/** `ceiling` defaults to `limit` (a hard-tier verdict, no grace band). */
function usageItem(
  used: number,
  limit: number | null,
  ceiling?: number | null
): UsageResourceItem {
  return {
    used,
    limit,
    ceiling: ceiling === undefined ? limit : ceiling,
    period_start: '2026-08-01',
    period_end: '2026-08-31',
    kind: 'flow',
  };
}

function mockExecutionUsage(item: UsageResourceItem | null) {
  (useResourceUsage as jest.Mock).mockImplementation((resource: string) =>
    resource === QuotaResource.TEST_EXECUTIONS ? item : null
  );
}

const rerunConfig = {
  testSetId: 'ts-1',
  testSetName: 'My Test Set',
  endpointId: 'ep-1',
  endpointName: 'My Endpoint',
  projectName: 'My Project',
  testRunId: 'run-1',
};

function renderRunDrawer(originalAttributes?: { trials?: number }) {
  return render(
    <RunDrawer
      open
      onClose={jest.fn()}
      onSuccess={jest.fn()}
      mode="rerunTestRun"
      data={{ ...rerunConfig, originalAttributes }}
    />
  );
}

describe('RunDrawer quota gate', () => {
  afterEach(() => {
    jest.clearAllMocks();
    mockTestSetTestCount = 1;
  });

  it('enables Run when usage has not reached the limit', () => {
    mockExecutionUsage(usageItem(50, 100));
    renderRunDrawer();

    expect(screen.getByRole('button', { name: /re-run tests/i })).toBeEnabled();
  });

  it('disables Run at the ceiling, not the bare limit', () => {
    // Soft tier: limit 100, 25% tolerance -> ceiling 125. Past the
    // advertised limit but still inside the grace band the backend allows.
    mockExecutionUsage(usageItem(110, 100, 125));
    renderRunDrawer();

    expect(screen.getByRole('button', { name: /re-run tests/i })).toBeEnabled();
  });

  it('disables Run once usage reaches the ceiling', () => {
    mockExecutionUsage(usageItem(125, 100, 125));
    renderRunDrawer();

    expect(
      screen.getByRole('button', { name: /re-run tests/i })
    ).toBeDisabled();
  });

  it('never blocks an unlimited resource', () => {
    mockExecutionUsage(usageItem(1_000_000, null, null));
    renderRunDrawer();

    expect(screen.getByRole('button', { name: /re-run tests/i })).toBeEnabled();
  });

  it('does not block while usage is still loading (useResourceUsage returns null)', () => {
    mockExecutionUsage(null);
    renderRunDrawer();

    expect(screen.getByRole('button', { name: /re-run tests/i })).toBeEnabled();
  });

  it('shows the quota-exhausted message in the drawer error slot once blocked', () => {
    mockExecutionUsage(usageItem(100, 100, 100));
    renderRunDrawer();

    expect(screen.getByRole('alert')).toHaveTextContent(
      /test executions limit/i
    );
  });

  it("disables Run when the run's tests don't fit in what's left", async () => {
    mockTestSetTestCount = 20;
    mockExecutionUsage(usageItem(90, 100));
    renderRunDrawer();

    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: /re-run tests/i })
      ).toBeDisabled()
    );
    expect(mockGetTestSetTests).toHaveBeenCalledWith('ts-1', { limit: 1 });
    expect(screen.getByRole('alert')).toHaveTextContent(
      /This needs 20 .+, but your organization has 10 left for this period\./
    );
  });

  it("keeps Run enabled when the run's tests exactly fit", async () => {
    mockTestSetTestCount = 20;
    mockExecutionUsage(usageItem(80, 100));
    renderRunDrawer();

    await waitFor(() => expect(mockGetTestSetTests).toHaveBeenCalled());
    // Let the fetched count land, so the gate is judging 20 tests, not 1.
    await act(async () => {});
    expect(screen.getByRole('button', { name: /re-run tests/i })).toBeEnabled();
  });

  it('counts a test once for each time it plays', async () => {
    mockTestSetTestCount = 20;
    mockExecutionUsage(usageItem(50, 100));
    renderRunDrawer({ trials: 3 });

    expect(
      await screen.findByText(/This needs 60 .+ has 50 left/)
    ).toBeInTheDocument();
    expect(screen.getByTestId('footer-summary')).toHaveTextContent(
      '1 run · 20 tests · 3 trials each'
    );
  });
});

function renderExecuteDrawer(testSetName?: string) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <RunDrawer
        open
        onClose={jest.fn()}
        mode="executeTestSet"
        data={{ testSetId: 'ts-1', testSetName }}
      />
    </QueryClientProvider>
  );
}

describe('RunDrawer sections', () => {
  beforeEach(() => mockExecutionUsage(usageItem(0, 100)));
  afterEach(() => jest.clearAllMocks());

  it('groups the fields into five sections', async () => {
    renderExecuteDrawer();

    for (const name of [
      'What to run',
      'Run against',
      'Scoring',
      'When',
      'More options',
    ]) {
      expect(
        screen.getByRole('button', { name: new RegExp(name) })
      ).toBeVisible();
    }
    await waitFor(() =>
      expect(screen.getByLabelText('Test Set')).toHaveValue('Safety checks')
    );
  });

  it('names a seeded test set on the first render, without loading it', async () => {
    renderExecuteDrawer('Safety checks');

    // No await: the caller's name is there before the fetch comes back.
    expect(screen.getByLabelText('Test Set')).toHaveValue('Safety checks');
    // Still there once the fetch lands.
    await act(async () => {});
    expect(screen.getByLabelText('Test Set')).toHaveValue('Safety checks');
  });

  it('picks the only endpoint and folds "Run against" to it', async () => {
    mockEndpointsResult.data = [
      { id: 'ep-1', name: 'visit_prep_chat', project_id: 'p-1' },
    ];
    try {
      renderExecuteDrawer();

      const runAgainst = screen.getByRole('button', { name: /run against/i });
      await waitFor(() =>
        expect(runAgainst).toHaveAttribute('aria-expanded', 'false')
      );
      expect(within(runAgainst).getByText('visit_prep_chat')).toBeVisible();
    } finally {
      mockEndpointsResult.data = [];
    }
  });

  it('never opens Run against on its way to folding it', async () => {
    mockEndpointsResult.data = [
      { id: 'ep-1', name: 'visit_prep_chat', project_id: 'p-1' },
    ];
    try {
      renderExecuteDrawer();

      const runAgainst = screen.getByRole('button', { name: /run against/i });
      // Before anything resolves. The endpoints arriving and one being picked
      // are two moments, and the section used to open in the gap between them.
      expect(runAgainst).toHaveAttribute('aria-expanded', 'false');
      expect(within(runAgainst).queryByText(/choose an endpoint/i)).toBeNull();

      await act(async () => {});

      expect(runAgainst).toHaveAttribute('aria-expanded', 'false');
      expect(within(runAgainst).getByText('visit_prep_chat')).toBeVisible();
    } finally {
      mockEndpointsResult.data = [];
    }
  });

  it('leaves the endpoint open to choose when there are several', async () => {
    mockEndpointsResult.data = [
      { id: 'ep-1', name: 'visit_prep_chat', project_id: 'p-1' },
      { id: 'ep-2', name: 'travel_agent', project_id: 'p-1' },
    ];
    try {
      renderExecuteDrawer();

      const runAgainst = screen.getByRole('button', { name: /run against/i });
      await act(async () => {});
      expect(runAgainst).toHaveAttribute('aria-expanded', 'true');
    } finally {
      mockEndpointsResult.data = [];
    }
  });

  it('names the endpoint a re-run was handed, with nothing to wait for', async () => {
    // Re-runs never pick an endpoint, so the effect that records the pick does
    // not run for them. Reading its flag here once left the section folded on a
    // blank summary for the whole life of the drawer.
    renderRunDrawer();

    const runAgainst = screen.getByRole('button', { name: /run against/i });
    await act(async () => {});
    expect(runAgainst).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByLabelText('Endpoint')).toHaveValue('My Endpoint');
  });

  it('shows a folded section as one summary line', () => {
    renderExecuteDrawer();

    const moreOptions = screen.getByRole('button', { name: /more options/i });
    expect(moreOptions).toHaveAttribute('aria-expanded', 'false');
    expect(
      within(moreOptions).getByText(
        '1 trial per test · Parallel · preflight on'
      )
    ).toBeInTheDocument();

    fireEvent.click(moreOptions);
    expect(moreOptions).toHaveAttribute('aria-expanded', 'true');
    expect(within(moreOptions).queryByText(/preflight on/)).toBeNull();
  });

  it('turns the drawer into a schedule when "Repeat" is picked', async () => {
    renderExecuteDrawer();

    expect(screen.getByTestId('footer-summary')).toHaveTextContent(/1 run/);
    fireEvent.click(screen.getByRole('button', { name: 'Repeat' }));

    expect(
      screen.getByRole('heading', { name: 'Schedule Test Set' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Schedule Run' })
    ).toBeInTheDocument();
    expect(screen.getByTestId('footer-summary')).toHaveTextContent(
      'Creates 1 schedule'
    );
    expect(
      screen.getByText("Schedules don't keep labels.")
    ).toBeInTheDocument();
  });

  it('says so in place when the tests carry no tags', async () => {
    mockTestSetTestTags = [];
    renderExecuteDrawer();

    await waitFor(() => expect(mockGetTestSetTestTags).toHaveBeenCalled());
    // The row is there whatever the tags turn out to be: appearing once they
    // loaded moved everything under it.
    const fold = screen.getByRole('button', { name: /tests to run/i });
    expect(within(fold).getByText('All tests')).toBeInTheDocument();

    fireEvent.click(fold);
    expect(screen.queryByLabelText('Tags on the tests')).toBeNull();
    expect(
      screen.getByText(/carry no tags, so every test runs/i)
    ).toBeInTheDocument();
  });

  it('keeps the row in place while the tags are still loading', async () => {
    mockTestSetTestTags = [{ name: 'smoke', test_count: 5 }];
    renderExecuteDrawer();

    // Before the request has resolved, so this is the frame that used to have
    // no row at all and then gained one.
    expect(
      screen.getByRole('button', { name: /tests to run/i })
    ).toBeInTheDocument();
    await waitFor(() => expect(mockGetTestSetTestTags).toHaveBeenCalled());
    expect(
      screen.getByRole('button', { name: /tests to run/i })
    ).toBeInTheDocument();
    mockTestSetTestTags = [];
  });

  it('counts only the tagged tests once a tag is picked', async () => {
    mockTestSetTestTags = [
      { name: 'billing', test_count: 2 },
      { name: 'smoke', test_count: 5 },
    ];
    renderExecuteDrawer();

    // Running part of a set is a thing few runs do, so the field sits behind a
    // fold under the test sets rather than in front of everyone.
    const fold = await screen.findByRole('button', { name: /tests to run/i });
    expect(fold).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(fold);

    const field = await screen.findByLabelText('Tags on the tests');
    fireEvent.mouseDown(field);
    fireEvent.click(await screen.findByRole('option', { name: /smoke/ }));

    await waitFor(() =>
      expect(mockGetTestSetTests).toHaveBeenLastCalledWith(
        expect.any(String),
        expect.objectContaining({
          $filter: "(_tags_relationship/any(t: t/tag/name eq 'smoke'))",
        })
      )
    );
    expect(screen.getByLabelText('Test Set')).toHaveValue('Safety checks');
    // Folded again, the row says what the run is narrowed to. "Tests to run"
    // and "Tagged smoke", not "run only some" beside "All tests".
    fireEvent.click(fold);
    expect(within(fold).getByText('Tagged smoke')).toBeInTheDocument();
    mockTestSetTestTags = [];
  });

  it('offers every tag any selected test set carries', async () => {
    mockGetTestSetTestTags.mockImplementation(id =>
      Promise.resolve(
        id === 'ts-1'
          ? [
              { name: 'billing', test_count: 2 },
              { name: 'smoke', test_count: 5 },
            ]
          : [{ name: 'smoke', test_count: 1 }]
      )
    );
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <RunDrawer
          open
          onClose={jest.fn()}
          mode="createFromGrid"
          data={{ selectedTestSetIds: ['ts-1', 'ts-2'] }}
        />
      </QueryClientProvider>
    );

    fireEvent.mouseDown(await screen.findByLabelText('Tags on the tests'));
    const options = await screen.findAllByRole('option');
    // "billing" is carried by ts-1 alone. It is still offered: picking it leaves
    // ts-2 with nothing to run, and a set with nothing to run is left out of the
    // batch and named first, rather than refusing the whole thing.
    expect(options.map(o => o.textContent)).toEqual([
      'billing2 tests',
      'smoke6 tests',
    ]);
    mockGetTestSetTestTags.mockImplementation(() =>
      Promise.resolve(mockTestSetTestTags)
    );
  });

  it('holds Run when every chosen set would be left out', async () => {
    mockGetTestSetTestTags.mockImplementation(() =>
      Promise.resolve([{ name: 'billing', test_count: 2 }])
    );
    // No test matches, so every set's count comes back zero.
    mockGetTestSetTests.mockImplementation(() =>
      Promise.resolve({ data: [], pagination: { totalCount: 0 } })
    );
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <RunDrawer
          open
          onClose={jest.fn()}
          mode="createFromGrid"
          data={{ selectedTestSetIds: ['ts-1', 'ts-2'] }}
        />
      </QueryClientProvider>
    );

    fireEvent.mouseDown(await screen.findByLabelText('Tags on the tests'));
    fireEvent.click(await screen.findByRole('option', { name: /billing/ }));

    await waitFor(() =>
      expect(
        screen.getByText(/test sets have nothing to run and will be left out/i)
      ).toBeInTheDocument()
    );
    // The server refuses a batch with nothing to run, and the drawer already
    // says so, so Run must not invite the attempt.
    expect(
      screen.getByRole('button', { name: /run test sets/i })
    ).toBeDisabled();
    mockGetTestSetTestTags.mockImplementation(() =>
      Promise.resolve(mockTestSetTestTags)
    );
  });

  it('opens on the seeded tag, for a list already narrowed to it', async () => {
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <RunDrawer
          open
          onClose={jest.fn()}
          mode="newTestRun"
          testSetTagSeed="nightly"
        />
      </QueryClientProvider>
    );

    // No toggling and no picking: the drawer opens on the tag the list was filtered to.
    expect(
      await screen.findByText('2 test sets: Billing, Claims')
    ).toBeInTheDocument();
  });

  it('names the sets with nothing to run, which the batch leaves out', async () => {
    // Billing has tests, Claims has none: the batch runs Billing and says so first.
    mockGetTestSetTests.mockImplementation((id?: string) =>
      Promise.resolve({
        data: [],
        pagination: { totalCount: id === 'ts-b' ? 0 : 4 },
      })
    );
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <RunDrawer
          open
          onClose={jest.fn()}
          mode="newTestRun"
          testSetTagSeed="nightly"
        />
      </QueryClientProvider>
    );

    expect(
      await screen.findByText(
        /Claims has nothing to run and will be left out\./
      )
    ).toBeInTheDocument();
    mockGetTestSetTests.mockImplementation(() =>
      Promise.resolve({
        data: [],
        pagination: { totalCount: mockTestSetTestCount },
      })
    );
  });

  it('runs every test set carrying a tag', async () => {
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <RunDrawer open onClose={jest.fn()} mode="newTestRun" />
      </QueryClientProvider>
    );

    fireEvent.click(screen.getByRole('button', { name: 'Every set tagged…' }));

    fireEvent.mouseDown(await screen.findByLabelText(/Test set tag/));
    fireEvent.click(await screen.findByRole('option', { name: 'nightly' }));

    expect(
      await screen.findByText('2 test sets: Billing, Claims')
    ).toBeInTheDocument();
    const whatToRun = screen.getByRole('button', { name: /what to run/i });
    fireEvent.click(whatToRun);
    expect(
      within(whatToRun).getByText('Sets tagged nightly · 2 test sets')
    ).toBeInTheDocument();

    // One schedule for the tag, not one per set it matches today.
    fireEvent.click(screen.getByRole('button', { name: 'Repeat' }));
    expect(screen.getByTestId('footer-summary')).toHaveTextContent(
      'Creates 1 schedule for the tag'
    );
  });

  it('offers a fixed list of sets, or a tag re-read at each run', async () => {
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <RunDrawer open onClose={jest.fn()} mode="newTestRun" />
      </QueryClientProvider>
    );

    // Two modes, not three: one set or several is how many you picked, not a
    // different kind of thing to run.
    expect(
      await screen.findByRole('button', { name: 'These test sets' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Every set tagged…' })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'One test set' })
    ).not.toBeInTheDocument();

    // A fixed list is the default, so the picker is already the one on screen.
    expect(
      screen.getByText(
        'Each test set becomes its own test run, all started together.'
      )
    ).toBeInTheDocument();
  });

  it('names the one test set picked in the list', async () => {
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <RunDrawer
          open
          onClose={jest.fn()}
          mode="createFromGrid"
          data={{ selectedTestSetIds: ['ts-1'] }}
        />
      </QueryClientProvider>
    );

    expect(await screen.findByText('Safety checks')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Run Test Set' })
    ).toBeInTheDocument();
  });

  it('drops a set the list picked, without closing the drawer', async () => {
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <RunDrawer
          open
          onClose={jest.fn()}
          mode="createFromGrid"
          data={{ selectedTestSetIds: ['ts-1', 'ts-2'] }}
        />
      </QueryClientProvider>
    );

    await screen.findByText('Safety checks');
    expect(screen.getByText('Billing rules')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Run Test Sets' })
    ).toBeInTheDocument();

    // The chips are the batch, so clearing one is how a set gets left out.
    fireEvent.click(screen.getAllByTestId('CancelIcon')[1]);

    await waitFor(() =>
      expect(screen.queryByText('Billing rules')).not.toBeInTheDocument()
    );
    expect(
      screen.getByRole('button', { name: 'Run Test Set' })
    ).toBeInTheDocument();
  });
});

describe('RunDrawer preflight', () => {
  const CHECKS = [
    {
      check_id: 'endpoint_connectivity',
      label: 'Endpoint Connectivity',
      applicable: true,
    },
    {
      check_id: 'requirement_metric_coverage',
      label: 'Requirement-Metric Coverage',
      applicable: true,
    },
  ];

  beforeEach(() => {
    mockExecutionUsage(usageItem(0, 100));
    mockRunPreflightChecks.mockResolvedValue({
      correlation_id: 'corr-1',
      checks: CHECKS,
    });
    mockExecuteBatchedTestRuns.mockResolvedValue({
      members: [{ id: 'run-1' }],
    });
  });

  afterEach(() => {
    jest.clearAllMocks();
    preflightHandlers = {};
  });

  /** The id the drawer sent with the request; events carrying any other are ignored. */
  function sentCorrelationId() {
    const calls = mockRunPreflightChecks.mock.calls;
    return calls[calls.length - 1][0].correlation_id;
  }

  function complete(payload: Record<string, unknown>) {
    act(() => {
      preflightHandlers['preflight.complete']({
        payload: {
          correlation_id: sentCorrelationId(),
          passed: 2,
          failed: 0,
          warnings: 0,
          skipped: 0,
          ...payload,
        },
      });
    });
  }

  async function startChecks() {
    renderRunDrawer();
    fireEvent.click(screen.getByRole('button', { name: /re-run tests/i }));
    await waitFor(() => expect(mockRunPreflightChecks).toHaveBeenCalled());
  }

  it('shows the checks in the drawer, in place of the form', async () => {
    await startChecks();

    expect(screen.getByRole('heading')).toHaveTextContent('Preflight checks');
    expect(screen.getByText('What to run')).not.toBeVisible();
    expect(
      await screen.findByText('Endpoint Connectivity')
    ).toBeInTheDocument();
  });

  it('keeps the form up until the request says which checks will run', async () => {
    let release: (value: unknown) => void = () => {};
    mockRunPreflightChecks.mockReturnValue(
      new Promise(resolve => {
        release = resolve;
      })
    );

    renderRunDrawer();
    fireEvent.click(screen.getByRole('button', { name: /re-run tests/i }));
    await waitFor(() => expect(mockRunPreflightChecks).toHaveBeenCalled());

    // In flight: the form is still there, so nothing has to guess how many
    // check rows to hold space for.
    expect(screen.getByText('What to run')).toBeVisible();
    expect(screen.getByRole('heading')).not.toHaveTextContent(
      'Preflight checks'
    );

    act(() => {
      release({ correlation_id: sentCorrelationId(), checks: CHECKS });
    });

    await waitFor(() =>
      expect(screen.getByRole('heading')).toHaveTextContent('Preflight checks')
    );
    expect(screen.getByText('What to run')).not.toBeVisible();
  });

  it('takes the drawer over even if the request names no checks', async () => {
    mockRunPreflightChecks.mockResolvedValue({
      correlation_id: 'corr-empty',
      checks: [],
    });

    renderRunDrawer();
    fireEvent.click(screen.getByRole('button', { name: /re-run tests/i }));

    // Gating on the list being non-empty would leave this stuck on the form.
    await waitFor(() =>
      expect(screen.getByRole('heading')).toHaveTextContent('Preflight checks')
    );
  });

  it('holds the run while the checks are still going', async () => {
    await startChecks();

    expect(screen.getByRole('button', { name: 'Checking…' })).toBeDisabled();
    expect(mockExecuteBatchedTestRuns).not.toHaveBeenCalled();
  });

  it('plays each test as often as chosen', async () => {
    renderRunDrawer({ trials: 2 });
    fireEvent.click(screen.getByRole('button', { name: /more options/i }));
    const slider = screen.getByRole('slider', { name: 'Trials per test' });
    expect(slider).toHaveAttribute('aria-valuetext', '2 trials');
    expect(slider).toHaveAccessibleDescription(/counts as a test execution/);
    fireEvent.change(slider, { target: { value: 3 } });
    expect(slider).toHaveAttribute('aria-valuetext', '3 trials');
    fireEvent.click(screen.getByRole('button', { name: /re-run tests/i }));
    await waitFor(() => expect(mockRunPreflightChecks).toHaveBeenCalled());
    complete({ summary: 'passed' });

    await waitFor(() =>
      expect(mockExecuteBatchedTestRuns).toHaveBeenCalledWith(
        expect.objectContaining({
          baseAttributes: expect.objectContaining({ trials: 3 }),
        })
      )
    );
  });

  it('runs straight away when every check passes', async () => {
    await startChecks();
    complete({ summary: 'passed' });

    await waitFor(() =>
      expect(mockExecuteBatchedTestRuns).toHaveBeenCalledTimes(1)
    );
  });

  it('waits for a second press when a check warns', async () => {
    await startChecks();
    complete({ summary: 'warning', passed: 1, warnings: 1 });

    expect(mockExecuteBatchedTestRuns).not.toHaveBeenCalled();
    const button = await screen.findByRole('button', {
      name: 'Execute Anyway',
    });
    fireEvent.click(button);

    await waitFor(() =>
      expect(mockExecuteBatchedTestRuns).toHaveBeenCalledTimes(1)
    );
  });

  it('offers another run of the checks after a failure', async () => {
    await startChecks();
    complete({ summary: 'failed', passed: 1, failed: 1 });

    const button = await screen.findByRole('button', {
      name: 'Run Checks Again',
    });
    fireEvent.click(button);

    await waitFor(() =>
      expect(mockRunPreflightChecks).toHaveBeenCalledTimes(2)
    );
    expect(mockExecuteBatchedTestRuns).not.toHaveBeenCalled();
  });

  it('ignores a complete event from an earlier run', async () => {
    await startChecks();

    act(() => {
      preflightHandlers['preflight.complete']({
        payload: {
          correlation_id: 'a-previous-run',
          summary: 'passed',
          passed: 2,
          failed: 0,
          warnings: 0,
          skipped: 0,
        },
      });
    });

    expect(mockExecuteBatchedTestRuns).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Checking…' })).toBeDisabled();
  });

  it('gives the form back, still filled in, on Back', async () => {
    await startChecks();
    complete({ summary: 'warning', passed: 1, warnings: 1 });

    fireEvent.click(await screen.findByRole('button', { name: 'Back' }));

    expect(screen.getByText('What to run')).toBeVisible();
    expect(screen.getByRole('heading')).not.toHaveTextContent(
      'Preflight checks'
    );
  });
});
