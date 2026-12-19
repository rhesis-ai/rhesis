/* eslint-disable @typescript-eslint/no-explicit-any */
import React from 'react';
import { render, screen, within, act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { axe } from 'jest-axe';
import '@testing-library/jest-dom';
import { EventType } from '@/utils/websocket/types';

let handlers: Record<string, (msg: any) => void> = {};
const mockIsConnected = { value: true };

jest.mock('@/hooks/useWebSocket', () => ({
  useWebSocket: (options: any) => {
    handlers = options.eventHandlers;
    return { isConnected: mockIsConnected.value };
  },
}));

import { PreflightPanel } from '@/components/common/preflight/PreflightPanel';
import type { PreflightOutcome } from '@/components/common/preflight/types';

const PER_SET = [
  { check_id: 'test_set_not_empty', label: 'Test Set Has Tests' },
  {
    check_id: 'requirement_metric_coverage',
    label: 'Requirement-Metric Coverage',
  },
  { check_id: 'metric_compatibility', label: 'Metric-Endpoint Compatibility' },
  { check_id: 'metric_functionality', label: 'Metric Functionality' },
];

function initialChecks(sets: { id: string; name: string }[]) {
  const multi = sets.length > 1;
  return [
    {
      check_id: 'endpoint_connectivity',
      label: 'Endpoint Connectivity',
      applicable: true,
    },
    {
      check_id: 'evaluation_model',
      label: 'Evaluation Model',
      applicable: true,
    },
    ...sets.flatMap(ts =>
      PER_SET.map(c => ({
        ...c,
        applicable: true,
        test_set_id: multi ? ts.id : undefined,
        test_set_name: multi ? ts.name : undefined,
        composite_key: multi ? `${c.check_id}:${ts.id}` : c.check_id,
      }))
    ),
  ];
}

const TWO_SETS = [
  { id: 'ts-1', name: 'Berlin to Prague' },
  { id: 'ts-2', name: 'Chemical Safety' },
];

function renderPanel(
  props: Partial<React.ComponentProps<typeof PreflightPanel>> = {}
) {
  const onOutcome = jest.fn();
  const onStart = jest.fn();
  const result = render(
    <PreflightPanel
      correlationId="corr-1"
      initialChecks={[]}
      testSetCount={1}
      outcome={null}
      onStart={onStart}
      onOutcome={onOutcome}
      {...props}
    />
  );
  return { ...result, onOutcome, onStart };
}

describe('PreflightPanel', () => {
  beforeEach(() => {
    handlers = {};
    mockIsConnected.value = true;
  });

  it('fires the request once the socket is up', () => {
    const { onStart } = renderPanel();
    expect(onStart).toHaveBeenCalledTimes(1);
  });

  it('shows one progress bar, and no spinner per check', () => {
    renderPanel({ testSetCount: 2, initialChecks: initialChecks(TWO_SETS) });

    expect(screen.getAllByRole('progressbar')).toHaveLength(1);
    expect(screen.getByText('0 of 10 checks complete…')).toBeInTheDocument();
  });

  it('fills the progress bar rather than removing it, so nothing shifts', () => {
    const outcome: PreflightOutcome = {
      kind: 'warning',
      passed: 9,
      failed: 0,
      warnings: 1,
    };
    renderPanel({
      testSetCount: 2,
      initialChecks: initialChecks(TWO_SETS),
      outcome,
    });

    const bar = screen.getByRole('progressbar');
    expect(bar).toHaveAttribute('aria-valuenow', '100');
    expect(
      screen.getByText('1 warning(s) detected. You can still execute.')
    ).toBeInTheDocument();
  });

  it('keeps a description line on a check that passes, so its row keeps its height', () => {
    renderPanel({
      testSetCount: 1,
      initialChecks: initialChecks([{ id: 'ts-1', name: 'Chemical Safety' }]),
    });

    // Pending: the default description stands in for the result.
    expect(
      screen.getByText('Testing endpoint reachability')
    ).toBeInTheDocument();

    act(() => {
      handlers[EventType.PREFLIGHT_CHECK_UPDATE]({
        payload: {
          check_id: 'endpoint_connectivity',
          label: 'Endpoint Connectivity',
          status: 'passed',
          message: 'Endpoint is reachable and responding',
          correlation_id: 'corr-1',
          composite_key: 'endpoint_connectivity',
        },
      });
    });

    // Passed: the real message takes its place, one line either way.
    expect(
      screen.getByText('Endpoint is reachable and responding')
    ).toBeInTheDocument();
  });

  it('gives each test set one row, with the shared checks above', () => {
    renderPanel({ testSetCount: 2, initialChecks: initialChecks(TWO_SETS) });

    expect(screen.getByText('Endpoint Connectivity')).toBeInTheDocument();

    const table = screen.getByRole('table');
    expect(within(table).getByText('Berlin to Prague')).toBeInTheDocument();
    expect(within(table).getByText('Chemical Safety')).toBeInTheDocument();
    // Four checks per set, named once in the row summary, not four rows each.
    expect(within(table).getAllByText('0 of 4 checks')).toHaveLength(2);
  });

  it('names the check behind a warning on the row', () => {
    renderPanel({ testSetCount: 2, initialChecks: initialChecks(TWO_SETS) });

    act(() => {
      handlers[EventType.PREFLIGHT_CHECK_UPDATE]({
        payload: {
          check_id: 'requirement_metric_coverage',
          label: 'Requirement-Metric Coverage',
          status: 'warning',
          message: '1 of 6 requirement(s) have tests no metric can score',
          correlation_id: 'corr-1',
          test_set_id: 'ts-1',
          test_set_name: 'Berlin to Prague',
          composite_key: 'requirement_metric_coverage:ts-1',
        },
      });
    });

    const row = screen.getByText('Berlin to Prague').closest('tr');
    expect(row).not.toBeNull();
    expect(
      within(row as HTMLElement).getByText('Requirement-Metric Coverage')
    ).toBeInTheDocument();
  });

  it('expands a row to the checks behind it', async () => {
    const user = userEvent.setup();
    renderPanel({ testSetCount: 2, initialChecks: initialChecks(TWO_SETS) });

    await user.click(
      screen.getByRole('button', {
        name: /Show checks for Berlin to Prague/i,
      })
    );

    expect(screen.getByText('Metric Functionality')).toBeInTheDocument();
  });

  it("ignores an event carrying another run's correlation id", () => {
    const { onOutcome } = renderPanel({
      testSetCount: 1,
      initialChecks: initialChecks([{ id: 'ts-1', name: 'Chemical Safety' }]),
    });

    act(() => {
      handlers[EventType.PREFLIGHT_COMPLETE]({
        payload: {
          correlation_id: 'a-previous-run',
          summary: 'passed',
          passed: 6,
          failed: 0,
          warnings: 0,
          skipped: 0,
        },
      });
    });

    expect(onOutcome).not.toHaveBeenCalled();
  });

  it('reports the outcome when the run completes', () => {
    const { onOutcome } = renderPanel({
      testSetCount: 1,
      initialChecks: initialChecks([{ id: 'ts-1', name: 'Chemical Safety' }]),
    });

    act(() => {
      handlers[EventType.PREFLIGHT_COMPLETE]({
        payload: {
          correlation_id: 'corr-1',
          summary: 'warning',
          passed: 5,
          failed: 0,
          warnings: 1,
          skipped: 0,
        },
      });
    });

    expect(onOutcome).toHaveBeenCalledWith({
      kind: 'warning',
      passed: 5,
      failed: 0,
      warnings: 1,
    });
  });

  it('lists checks without a table for a single test set', () => {
    renderPanel({
      testSetCount: 1,
      initialChecks: initialChecks([{ id: 'ts-1', name: 'Chemical Safety' }]),
    });

    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.getByText('Metric Functionality')).toBeInTheDocument();
  });

  it("shows a warning's issues open, one per line, naming each metric", async () => {
    const { container } = renderPanel({
      testSetCount: 1,
      initialChecks: initialChecks([{ id: 'ts-1', name: 'Chemical Safety' }]),
    });

    act(() => {
      handlers[EventType.PREFLIGHT_CHECK_UPDATE]({
        payload: {
          check_id: 'metric_compatibility',
          label: 'Metric-Endpoint Compatibility',
          status: 'warning',
          message: "2 metrics can't all be judged",
          detail:
            "Refund policy: Each tool call can't be judged on Support REST. Map tool_calls.\nAnswer correctness is left out. No test has an expected response.",
          correlation_id: 'corr-1',
          composite_key: 'metric_compatibility',
        },
      });
    });

    expect(screen.getByText(/Refund policy: Each tool call/)).toBeVisible();
    expect(screen.getByText(/Answer correctness is left out/)).toBeVisible();
    expect(
      screen.queryByRole('button', { name: /Metric-Endpoint Compatibility/ })
    ).toBeNull();
    expect(await axe(container)).toHaveNoViolations();
  });
});
