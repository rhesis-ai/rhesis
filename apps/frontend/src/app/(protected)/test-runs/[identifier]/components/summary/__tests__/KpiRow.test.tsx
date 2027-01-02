import React from 'react';
import { render, screen, fireEvent, waitFor, within } from '@/test-utils';
import '@testing-library/jest-dom';
import lightTheme from '@/styles/theme';
import KpiRow from '../KpiRow';
import RunClockProvider from '../RunClockProvider';
import type { TestTimingMap } from '../verdict-timeline';
import type {
  VerdictMatrix,
  VerdictRow,
  TestRunDetail,
} from '@/utils/api-client/interfaces/test-run';

// The Usage card fetches its own totals; drive them rather than the network.
// Only the hook is stubbed. isCostKnown stays real, so these assertions
// exercise the actual "is this zero a figure or a shrug" rule.
jest.mock('../../../hooks/useTestRunUsage', () => ({
  ...jest.requireActual('../../../hooks/useTestRunUsage'),
  useTestRunUsageQueryState: jest.fn(() => ({
    usage: null,
    isLoading: false,
    isError: false,
    isSuccess: false,
  })),
}));

import { useTestRunUsageQueryState } from '../../../hooks/useTestRunUsage';
import type { TraceMetricsResponse } from '@/utils/api-client/interfaces/telemetry';

function mockUsage(
  usage: Partial<TraceMetricsResponse> | null,
  state: { isLoading?: boolean; isError?: boolean; isSuccess?: boolean } = {}
) {
  (useTestRunUsageQueryState as jest.Mock).mockReturnValue({
    usage,
    isLoading: state.isLoading ?? false,
    isError: state.isError ?? false,
    isSuccess: state.isSuccess ?? usage !== null,
  });
}

/** Hovers the (i) next to the Cost title (the Verdicts card has one too). */
async function openCostTooltip() {
  const card = screen.getByText('Cost').closest('.MuiCard-root');
  if (!(card instanceof HTMLElement)) throw new Error('Cost card not found');
  fireEvent.mouseOver(within(card).getByTestId('InfoOutlinedIcon'));
  return screen.findByRole('tooltip');
}

beforeEach(() => {
  mockUsage(null);
});

beforeAll(() => {
  HTMLCanvasElement.prototype.getContext = jest.fn().mockReturnValue({
    clearRect: jest.fn(),
    save: jest.fn(),
    restore: jest.fn(),
    scale: jest.fn(),
    beginPath: jest.fn(),
    roundRect: jest.fn(),
    rect: jest.fn(),
    fill: jest.fn(),
    stroke: jest.fn(),
    fillStyle: '',
    strokeStyle: '',
    lineWidth: 0,
    globalAlpha: 1,
  });
});

function renderWithClock(ui: React.ReactElement) {
  return render(<RunClockProvider active={false}>{ui}</RunClockProvider>);
}

const EMPTY_TIMINGS: TestTimingMap = new Map();

function makeRow(overrides: Partial<VerdictRow> = {}): VerdictRow {
  return {
    requirement_id: 'req-1',
    metric_key: 'm1',
    metric_name: 'm1',
    metric_id: null,
    ambiguous: false,
    verdicts: '',
    overrides: '',
    passed: 0,
    failed: 0,
    pending: 0,
    ...overrides,
  };
}

function makeMatrix(
  kpiOverrides: Partial<VerdictMatrix['kpis']> = {},
  overrides: Partial<VerdictMatrix> = {}
): VerdictMatrix {
  return {
    test_run_id: 'run-1',
    project_id: 'proj-1',
    status: 'completed',
    is_terminal: true,
    version: 1,
    test_ids: ['t1'],
    test_started_ds: null,
    test_generated_ds: null,
    test_resolved_ds: null,
    elapsed_ds: null,
    test_status: '.',
    requirements: [],
    rows: [],
    kpis: {
      pass_rate: null,
      tests_executed: 0,
      tests_total: 0,
      verdicts_resolved: 0,
      verdicts_planned: 0,
      failures: 0,
      annotations_count: 0,
      ...kpiOverrides,
    },
    ...overrides,
  };
}

function makeTestRun(overrides: Partial<TestRunDetail> = {}): TestRunDetail {
  return {
    id: 'run-1',
    name: 'Test Run 1',
    status: { name: 'Completed' },
    attributes: {
      started_at: '2026-01-01T00:00:00Z',
      completed_at: '2026-01-01T00:00:24Z',
    },
    ...overrides,
  } as TestRunDetail;
}

function makeRescoreRun(): TestRunDetail {
  return makeTestRun({
    test_configuration: {
      id: '00000000-0000-4000-8000-000000000001',
      endpoint_id: '00000000-0000-4000-8000-000000000002',
      test_set_id: '00000000-0000-4000-8000-000000000003',
      user_id: '00000000-0000-4000-8000-000000000004',
      attributes: {
        is_rescore: true,
        reference_test_run_id: 'ref-run-1',
      },
    },
  });
}

describe('KpiRow', () => {
  it('displays dash for null pass rate', () => {
    renderWithClock(
      <KpiRow
        matrix={makeMatrix()}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.getByText('--')).toBeInTheDocument();
  });

  it('displays pass rate to one decimal place, with % as a suffix', () => {
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({ pass_rate: 0.85 })}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.getByText('85.0')).toBeInTheDocument();
    expect(screen.getByText('%')).toBeInTheDocument();
  });

  it('shows the interval of a finished run, counting each test once', () => {
    const row = (isRunning: boolean) => (
      <KpiRow
        matrix={makeMatrix(
          { pass_rate: 0.75, failures: 1, tests_total: 5 },
          {
            test_ids: ['t1', 't2', 't3', 't4', 't5'],
            test_status: 'PPPFS',
            // A reviewer passed the third test; its metric still says failed.
            rows: [makeRow({ verdicts: 'PPFFS', passed: 2, failed: 2 })],
          }
        )}
        testRun={makeTestRun()}
        isRunning={isRunning}
        testIds={['t1', 't2', 't3', 't4', 't5']}
        timings={EMPTY_TIMINGS}
      />
    );
    const { unmount } = renderWithClock(row(false));
    // 3 of the 4 judged tests: the inconclusive one doesn't count.
    expect(
      screen.getByText(/^3 of 4 judged tests\s*Confidence 30–\u206095%/)
    ).toBeInTheDocument();
    const help = screen.getByRole('link', {
      name: 'About the confidence range',
    });
    expect(help).toHaveAttribute('href', expect.stringMatching(/#pass-rate$/));
    expect(help).toHaveAccessibleDescription(/95% confidence interval/);
    unmount();

    renderWithClock(row(true));
    expect(screen.queryByText(/Confidence/)).not.toBeInTheDocument();
  });

  const finished = (
    kpis: Partial<VerdictMatrix['kpis']>,
    testStatus: string,
    onViewMixed?: () => void,
    trials = 1
  ) => {
    const ids = [...testStatus].map((_, index) => `t${index}`);
    return renderWithClock(
      <KpiRow
        matrix={makeMatrix(kpis, {
          test_ids: ids,
          test_status: testStatus,
          rows: [makeRow({ verdicts: testStatus })],
        })}
        testRun={makeTestRun({
          attributes: { ...makeTestRun().attributes, trials },
        })}
        isRunning={false}
        testIds={ids}
        timings={EMPTY_TIMINGS}
        onViewMixed={onViewMixed}
      />
    );
  };

  it('names the trials and links to the tests with mixed ones', () => {
    const onViewMixed = jest.fn();
    finished({ mixed_tests: 1 }, 'PF', onViewMixed, 3);
    expect(screen.getByText(/^3 trials each · 0m 24s/)).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole('button', { name: '1 test had mixed trials' })
    );
    expect(onViewMixed).toHaveBeenCalled();
  });

  it('says nothing about trials in a run without them', () => {
    finished({ mixed_tests: 0 }, 'PF');
    expect(screen.getByText('Ran for 0m 24s')).toBeInTheDocument();
    expect(screen.queryByText(/trials/)).not.toBeInTheDocument();
  });

  it('says a finished run judged nothing instead of 0 passed', () => {
    finished({}, 'SS');
    expect(screen.getByText('No judged tests')).toBeInTheDocument();
  });

  it('displays tests executed as value/suffix', () => {
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({
          tests_executed: 5,
          tests_total: 10,
        })}
        testRun={makeTestRun()}
        isRunning={true}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.getByText('5')).toBeInTheDocument();
    expect(screen.getByText('/ 10')).toBeInTheDocument();
  });

  it('displays "Verdicts" title with value/suffix', () => {
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({
          verdicts_resolved: 8,
          verdicts_planned: 20,
        })}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.getByText('Verdicts')).toBeInTheDocument();
    expect(screen.getByText('8')).toBeInTheDocument();
    expect(screen.getByText('/ 20')).toBeInTheDocument();
  });

  it('becomes a "Failures" card leading with the failure count when failures exist', () => {
    const rows = [makeRow({ metric_key: 'm1', failed: 3 })];
    renderWithClock(
      <KpiRow
        matrix={makeMatrix(
          {
            failures: 3,
            tests_total: 38,
            verdicts_resolved: 8,
            verdicts_planned: 20,
          },
          { rows }
        )}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.getByText('Failures')).toBeInTheDocument();
    expect(screen.queryByText('Verdicts')).not.toBeInTheDocument();
    // The headline number is now the failure count, not verdicts resolved,
    // suffixed the same "/ total" way every other card's headline is. No
    // "failed" label on the number itself -- the card title already says it.
    expect(screen.getByText('3')).toHaveStyle({
      color: lightTheme.palette.error.main,
    });
    // Scoped to the Failures card itself -- "/ 38" also appears on the Tests
    // executed card here, since both share kpis.tests_total as denominator.
    const failuresCard = screen.getByText('Failures').closest('.MuiCard-root');
    expect(failuresCard).not.toBeNull();
    expect(
      within(failuresCard as HTMLElement).getByText('/ 38')
    ).toBeInTheDocument();
    // Verdicts resolved/planned moves down to the subtitle instead.
    expect(screen.getByText(/8 of 20 verdicts/)).toBeInTheDocument();
    expect(screen.getByText(/1 metric affected/)).toBeInTheDocument();
  });

  it('names errored tests in the Failures subtitle', () => {
    // Nicolai's run: the one failure is a test that errored with no metrics,
    // so every verdict resolved and none failed.
    renderWithClock(
      <KpiRow
        matrix={makeMatrix(
          {
            failures: 1,
            tests_total: 5,
            verdicts_resolved: 10,
            verdicts_planned: 10,
          },
          { test_ids: ['t1', 't2', 't3', 't4', 't5'], test_status: 'PEPPP' }
        )}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.getByText('10 of 10 verdicts · 1 error')).toBeInTheDocument();
  });

  it('shows no subtitle on the Verdicts card when there are no failures', () => {
    const rows = [
      makeRow({
        requirement_id: 'req-1',
        metric_key: 'm1',
        verdicts: 'PPPPP',
        passed: 5,
      }),
    ];
    renderWithClock(
      <KpiRow
        matrix={makeMatrix(
          { failures: 0 },
          {
            requirements: [
              {
                id: 'req-1',
                name: 'Req1',
                metric_keys: ['m1'],
                test_status: '',
              },
            ],
            rows,
          }
        )}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.queryByText(/failed/)).not.toBeInTheDocument();
    expect(screen.queryByText(/verdicts|blocks/)).not.toBeInTheDocument();
  });

  it("counts a metric-less requirement's tests in the pass rate strip", () => {
    renderWithClock(
      <KpiRow
        matrix={makeMatrix(
          { failures: 1 },
          {
            test_ids: ['t1', 't2'],
            requirements: [
              {
                id: 'req-1',
                name: 'Req1',
                metric_keys: ['m1'],
                test_status: 'PX',
              },
              { id: 'req-2', name: 'Bare', metric_keys: [], test_status: 'XE' },
            ],
            rows: [makeRow({ verdicts: 'PX', passed: 1 })],
          }
        )}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={['t1', 't2']}
        timings={EMPTY_TIMINGS}
      />
    );
    // Without the placeholder row, t2 reads as not applicable -- drawn grey
    // with no failure, beside a Failures card that says there is one.
    expect(screen.getByText('1 of 2 tests')).toBeInTheDocument();
    expect(
      screen.getByRole('img', {
        name: 'Pass rate: 1 of 2 tests passed. Failure at test 2.',
      })
    ).toBeInTheDocument();
  });

  it('shows progress bar when running', () => {
    const { container } = renderWithClock(
      <KpiRow
        matrix={makeMatrix({
          tests_executed: 5,
          tests_total: 10,
        })}
        testRun={makeTestRun()}
        isRunning={true}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    const progressBar = container.querySelector('[role="progressbar"]');
    expect(progressBar).toBeTruthy();
    expect(progressBar?.getAttribute('aria-valuenow')).toBe('50');
  });

  it('shows progress bar when terminal too, filled to completion', () => {
    const { container } = renderWithClock(
      <KpiRow
        matrix={makeMatrix({
          tests_executed: 10,
          tests_total: 10,
        })}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    const progressBar = container.querySelector('[role="progressbar"]');
    expect(progressBar).toBeTruthy();
    expect(progressBar?.getAttribute('aria-valuenow')).toBe('100');
  });

  it('shows a "N of M tests" subtitle and sparkline strip on the Pass Rate card', () => {
    const rows = [
      makeRow({
        metric_key: 'm1',
        verdicts: 'PPF',
        passed: 2,
        failed: 1,
        pending: 0,
      }),
    ];
    renderWithClock(
      <KpiRow
        matrix={makeMatrix(
          { pass_rate: 0.5 },
          {
            test_ids: ['t1', 't2', 't3'],
            requirements: [
              {
                id: 'req-1',
                name: 'Req1',
                metric_keys: ['m1'],
                test_status: '',
              },
            ],
            rows,
          }
        )}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={['t1', 't2', 't3']}
        timings={EMPTY_TIMINGS}
      />
    );
    // 2 of 3 tests passed (verdicts 'PPF')
    expect(screen.getByText('2 of 3 tests')).toBeInTheDocument();
  });

  it('shows elapsed run time on the Tests Executed card when terminal', () => {
    renderWithClock(
      <KpiRow
        matrix={makeMatrix()}
        testRun={makeTestRun({
          attributes: {
            started_at: '2026-01-01T00:00:00Z',
            completed_at: '2026-01-01T00:00:24Z',
          },
        })}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.getByText('Ran for 0m 24s')).toBeInTheDocument();
  });

  it('does not show elapsed time while running', () => {
    renderWithClock(
      <KpiRow
        matrix={makeMatrix()}
        testRun={makeTestRun()}
        isRunning={true}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.queryByText(/Ran for/)).not.toBeInTheDocument();
  });

  it('calls onViewFailures when the Failures card is clicked and failures exist', () => {
    const onViewFailures = jest.fn();
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({ failures: 2 })}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
        onViewFailures={onViewFailures}
      />
    );
    fireEvent.click(screen.getByText('Failures'));
    expect(onViewFailures).toHaveBeenCalledTimes(1);
  });

  it('does not make the Verdicts card clickable when there are no failures', () => {
    const onViewFailures = jest.fn();
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({ failures: 0 })}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
        onViewFailures={onViewFailures}
      />
    );
    fireEvent.click(screen.getByText('Verdicts'));
    expect(onViewFailures).not.toHaveBeenCalled();
  });

  it('omits the Cost card until the token and cost numbers arrive', () => {
    // Showing zeros would read as "this run cost nothing", which is a different
    // claim from "we do not know yet".
    mockUsage(null);
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.queryByText('Cost')).not.toBeInTheDocument();
  });

  it('does not claim there is no endpoint cost while usage is loading', () => {
    mockUsage(null, { isLoading: true });
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={makeRescoreRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );

    expect(screen.queryByText('Cost')).not.toBeInTheDocument();
    expect(screen.queryByText('No endpoint cost')).not.toBeInTheDocument();
    expect(
      screen.queryByText(/No endpoint calls were made/)
    ).not.toBeInTheDocument();
  });

  it('does not claim there is no endpoint cost when usage loading fails', () => {
    mockUsage(null, { isError: true });
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={makeRescoreRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );

    expect(screen.queryByText('Cost')).not.toBeInTheDocument();
    expect(screen.queryByText('No endpoint cost')).not.toBeInTheDocument();
    expect(
      screen.queryByText(/No endpoint calls were made/)
    ).not.toBeInTheDocument();
  });

  it('shows a Cost card with a reference link for a rescore with no traced usage', () => {
    mockUsage(null, { isSuccess: true });
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={makeRescoreRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );

    expect(screen.getByText('Cost')).toBeInTheDocument();
    expect(screen.getByText('No cost data')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'reference run' })).toHaveAttribute(
      'href',
      '/test-runs/ref-run-1'
    );
    expect(screen.getByText(/No endpoint calls were made/)).toBeInTheDocument();
  });

  it('uses run_config for rescore detection and configuration for the reference link', () => {
    mockUsage(null, { isSuccess: true });

    const baseRun = makeRescoreRun();
    const testRun = {
      ...baseRun,
      attributes: {
        run_config: { is_rescore: true },
      },
      test_configuration: baseRun.test_configuration && {
        ...baseRun.test_configuration,
        attributes: {
          reference_test_run_id: 'ref-run-1',
        },
      },
    } as TestRunDetail;

    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={testRun}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );

    expect(screen.getByText('Cost')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'reference run' })).toHaveAttribute(
      'href',
      '/test-runs/ref-run-1'
    );
    expect(screen.getByText(/No endpoint calls were made/)).toBeInTheDocument();
  });

  it('preserves actual cost and shows the reference link for a rescore with traced usage', () => {
    mockUsage({
      total_traces: 12,
      enriched_traces: 12,
      priced_traces: 12,
      total_spans: 190,
      total_tokens: 45735,
      total_input_tokens: 40000,
      total_output_tokens: 5735,
      total_cost_usd: 0.012695,
      models_used: ['gpt-4o'],
      providers_used: ['openai'],
    });

    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={makeRescoreRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );

    expect(screen.getByText('$0.01')).toBeInTheDocument();
    expect(screen.getByText('45,735 tokens')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'reference run' })).toHaveAttribute(
      'href',
      '/test-runs/ref-run-1'
    );
    expect(
      screen.queryByText(/No endpoint calls were made/)
    ).not.toBeInTheDocument();
  });
  it('leads the Cost card with cost, explained by tokens and the model', () => {
    mockUsage({
      total_traces: 12,
      enriched_traces: 12,
      priced_traces: 12,
      total_spans: 190,
      total_tokens: 45735,
      total_input_tokens: 40000,
      total_output_tokens: 5735,
      total_cost_usd: 0.012695,
      models_used: ['gpt-4o'],
      providers_used: ['openai'],
    });
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.getByText('Cost')).toBeInTheDocument();
    // The money formatter drops to two decimals above a cent, same as the
    // Traces page.
    expect(screen.getByText('$0.01')).toBeInTheDocument();
    expect(screen.getByText('45,735 tokens')).toBeInTheDocument();
    expect(screen.getByText('openai/gpt-4o')).toBeInTheDocument();
    expect(screen.queryByText('No cost data')).not.toBeInTheDocument();
    expect(screen.queryByText(/40,000 input/)).not.toBeInTheDocument();
  });

  it('puts input and output tokens in the Cost tooltip', async () => {
    // Two separate figures rather than parts of the total: ADK counts cached
    // tokens in the total, so 40,000 + 3,000 need not add up to 45,735.
    mockUsage({
      total_traces: 12,
      enriched_traces: 12,
      priced_traces: 12,
      total_spans: 190,
      total_tokens: 45735,
      total_input_tokens: 40000,
      total_output_tokens: 3000,
      total_cost_usd: 0.012695,
    });
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    const tooltip = await openCostTooltip();
    expect(
      await within(tooltip).findByText('40,000 input tokens')
    ).toBeInTheDocument();
    expect(
      within(tooltip).getByText('3,000 output tokens')
    ).toBeInTheDocument();
    expect(tooltip).toHaveTextContent(
      'What the LLM calls traced during this run cost'
    );
  });

  it('leaves the token lines out of the Cost tooltip when both are zero', async () => {
    mockUsage({
      total_traces: 1,
      enriched_traces: 1,
      priced_traces: 1,
      total_spans: 2,
      total_tokens: 10,
      total_input_tokens: 0,
      total_output_tokens: 0,
      total_cost_usd: 0.001,
    });
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    const tooltip = await openCostTooltip();
    await waitFor(() => {
      expect(tooltip).toHaveTextContent(
        'What the LLM calls traced during this run cost'
      );
    });
    expect(tooltip).not.toHaveTextContent('input tokens');
    expect(tooltip).not.toHaveTextContent('output tokens');
  });

  it('holds the card back entirely for a run that traced nothing', () => {
    // An endpoint with no instrumentation produces no traces, so there is no
    // usage rather than usage of zero. "0 tokens, no cost data" would be an
    // answer to a question nobody asked.
    mockUsage({
      total_traces: 0,
      enriched_traces: 0,
      priced_traces: 0,
      total_spans: 0,
      total_tokens: 0,
      total_cost_usd: 0,
    });
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.queryByText('Cost')).not.toBeInTheDocument();
    expect(screen.queryByText('No cost data')).not.toBeInTheDocument();
  });

  it('shows a long model name in full rather than clipping it', () => {
    // The card is narrow; half a name answers nothing, so the line wraps.
    mockUsage({
      total_traces: 6,
      enriched_traces: 6,
      priced_traces: 6,
      total_spans: 60,
      total_tokens: 112557,
      total_cost_usd: 0.03,
      models_used: ['gemini-2.5-flash-preview-09-2025'],
      providers_used: ['gemini'],
    });
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    const label = screen.getByText('gemini/gemini-2.5-flash-preview-09-2025');
    expect(label).toBeInTheDocument();
    expect(label).not.toHaveStyle({ textOverflow: 'ellipsis' });
  });

  it('names only the first model, with a count for the rest', () => {
    mockUsage({
      total_traces: 4,
      enriched_traces: 4,
      priced_traces: 4,
      total_spans: 20,
      total_tokens: 900,
      total_cost_usd: 0.05,
      models_used: ['gpt-4o', 'claude-sonnet-4', 'gemini-2.5-flash'],
      providers_used: ['openai', 'anthropic', 'gemini'],
    });
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.getByText('openai/gpt-4o +2')).toBeInTheDocument();
  });

  it('drops the model when the run reported none', () => {
    mockUsage({
      total_traces: 2,
      enriched_traces: 2,
      priced_traces: 2,
      total_spans: 6,
      total_tokens: 400,
      total_cost_usd: 0.004,
      models_used: [],
      providers_used: [],
    });
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    // No trailing separator with nothing after it.
    expect(screen.getByText('400 tokens')).toBeInTheDocument();
    expect(screen.queryByText('·')).not.toBeInTheDocument();
  });

  it('says there is no cost data, and why, when nothing could be priced', async () => {
    // Tokens come off the spans immediately; cost waits for enrichment, and
    // never arrives for a model with no published price. A $0.00 here would
    // claim the run was free, which is the one reading that is certainly wrong.
    mockUsage({
      total_traces: 3,
      enriched_traces: 3,
      priced_traces: 0,
      total_spans: 40,
      total_tokens: 9120,
      total_input_tokens: 8000,
      total_output_tokens: 1120,
      total_cost_usd: 0,
    });
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.getByText('No cost data')).toBeInTheDocument();
    expect(screen.getByText(/9,120 tokens/)).toBeInTheDocument();
    expect(screen.queryByText('$0.00')).not.toBeInTheDocument();

    const tooltip = await openCostTooltip();
    expect(
      await within(tooltip).findByText('8,000 input tokens')
    ).toBeInTheDocument();
    expect(
      within(tooltip).getByText('1,120 output tokens')
    ).toBeInTheDocument();
    expect(tooltip).toHaveTextContent(
      'Rhesis works out cost from the model name'
    );
  });

  it('says it is still working while enrichment has traces left', async () => {
    // Distinct from "nothing here can be priced": that one is final and gets
    // an explanation, this one just needs a moment.
    mockUsage({
      total_traces: 10,
      enriched_traces: 4,
      priced_traces: 0,
      total_spans: 30,
      total_tokens: 2200,
      total_input_tokens: 1800,
      total_output_tokens: 400,
      total_cost_usd: 0,
    });
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.getByText('Working out the cost')).toBeInTheDocument();
    expect(screen.queryByText('No cost data')).not.toBeInTheDocument();

    const tooltip = await openCostTooltip();
    expect(
      await within(tooltip).findByText('1,800 input tokens')
    ).toBeInTheDocument();
    expect(within(tooltip).getByText('400 output tokens')).toBeInTheDocument();
  });

  it('links the unpriced explanation to the costs documentation', () => {
    mockUsage({
      total_traces: 1,
      enriched_traces: 1,
      priced_traces: 0,
      total_spans: 2,
      total_tokens: 10,
      total_cost_usd: 0,
    });
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.getByRole('link', { name: 'Why?' })).toHaveAttribute(
      'href',
      expect.stringContaining('tracing/costs')
    );
  });

  it('shows $0.00 when the run really was free', () => {
    // Priced traces that add up to nothing. "No cost data" above is for a zero
    // nobody computed; this one is an answer.
    mockUsage({
      total_traces: 2,
      enriched_traces: 2,
      priced_traces: 2,
      total_spans: 8,
      total_tokens: 640,
      total_cost_usd: 0,
    });
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={makeTestRun()}
        isRunning={false}
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(screen.getByText('$0.00')).toBeInTheDocument();
    expect(screen.queryByText('No cost data')).not.toBeInTheDocument();
  });

  it('tells the hook whether the run is still going', () => {
    // The hook stops polling on its own terms; it cannot work out on its own
    // that a run is mid-flight.
    mockUsage({
      total_traces: 1,
      enriched_traces: 0,
      priced_traces: 0,
      total_spans: 1,
      total_tokens: 5,
      total_cost_usd: 0,
    });
    const testRun = makeTestRun();
    renderWithClock(
      <KpiRow
        matrix={makeMatrix({})}
        testRun={testRun}
        isRunning
        testIds={[]}
        timings={EMPTY_TIMINGS}
      />
    );
    expect(useTestRunUsageQueryState).toHaveBeenCalledWith(testRun.id, true);
  });
});
