/* eslint-disable @typescript-eslint/no-explicit-any */
import React from 'react';
import { render, screen, fireEvent } from '@/test-utils';
import '@testing-library/jest-dom';

import TracesClient from '../TracesClient';
import { SkeletonMode } from '@/components/loading/SkeletonMode';

const mockReplace = jest.fn();
jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mockReplace, push: jest.fn() }),
  usePathname: () => '/traces',
}));

jest.mock('@/contexts/ActiveProjectContext', () => ({
  useActiveProject: () => ({ activeProject: { id: 'proj-1' }, loading: false }),
}));

const mockUseList = jest.fn();
jest.mock('@/hooks/useList', () => ({
  useList: (descriptor: any, options: any) => mockUseList(descriptor, options),
}));

const mockDrawerProps = jest.fn();
jest.mock('../TraceDrawer', () => ({
  __esModule: true,
  default: (props: any) => {
    mockDrawerProps(props);
    return null;
  },
}));

jest.mock('../TraceMetricsSummary', () => ({
  __esModule: true,
  default: () => null,
}));

jest.mock('../TraceFilterDrawer', () => ({
  __esModule: true,
  default: () => null,
}));

jest.mock('../TargetFilterChip', () => ({
  __esModule: true,
  default: ({ onRemove, onShowSpans }: any) => (
    <>
      <button onClick={() => onRemove()}>remove target</button>
      {onShowSpans && <button onClick={onShowSpans}>show spans</button>}
    </>
  ),
}));

const mockCan = jest.fn(() => true);
jest.mock('@/components/common/Can', () => ({
  useCan: () => mockCan(),
  useCanWithStatus: () => ({ allowed: true, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));

const mockRescoreProps = jest.fn();
jest.mock('../RescoreTracesDrawer', () => ({
  __esModule: true,
  default: (props: any) => {
    mockRescoreProps(props);
    return null;
  },
}));

// The real tables (and their toolbar) need a grid; these read the same toolbar
// context and offer the switch, the re-score button and one clickable row.
function MockSwitch() {
  const { TracesToolbarContext } = jest.requireActual('../TracesToolbar');
  // The real control, so these tests drive the switch people actually see.
  const SelectionModeToggle = jest.requireActual(
    '@/components/common/SelectionModeToggle'
  ).default;
  const { onViewChange, onRescore, selection } = React.useContext(
    TracesToolbarContext
  ) as any;
  return (
    <>
      {onViewChange && (
        <>
          <button onClick={() => onViewChange('traces')}>Traces</button>
          <button onClick={() => onViewChange('spans')}>Spans</button>
        </>
      )}
      {selection && (
        <SelectionModeToggle
          checked={selection.checked}
          onChange={selection.onChange}
          label={selection.label}
        />
      )}
      {onRescore && <button onClick={onRescore}>Re-score traces</button>}
    </>
  );
}

jest.mock('../TracesTable', () => ({
  __esModule: true,
  default: ({ onRowClick, loading, selectable, onSelectedIdsChange }: any) => (
    <div
      data-testid="traces-table"
      data-loading={String(loading)}
      data-selectable={String(Boolean(selectable))}
    >
      <MockSwitch />
      <button onClick={() => onRowClick('trace-9', 'proj-1')}>trace row</button>
      <button onClick={() => onSelectedIdsChange(['trace-9', 'trace-8'])}>
        tick two traces
      </button>
    </div>
  ),
}));

jest.mock('../SpansTable', () => ({
  __esModule: true,
  default: ({ onRowClick }: any) => (
    <div>
      <MockSwitch />
      <button
        onClick={() =>
          onRowClick({
            trace_id: 'trace-1',
            project_id: 'proj-1',
            span_id: 'span-7',
          })
        }
      >
        span row
      </button>
    </div>
  ),
}));

function listResult() {
  return {
    data: [{ id: 'row' }],
    totalCount: 1,
    isLoading: false,
    error: null,
    refresh: jest.fn(),
    page: 0,
    rowsPerPage: 50,
    onPageChange: jest.fn(),
    onRowsPerPageChange: jest.fn(),
    sortModel: [],
    onSortModelChange: jest.fn(),
  };
}

function enabledLists(): string[] {
  const last = new Map<string, boolean>();
  mockUseList.mock.calls.forEach(([descriptor, options]) =>
    last.set(descriptor.resource, options.enabled)
  );
  return [...last].filter(([, enabled]) => enabled).map(([name]) => name);
}

function lastDrawerProps() {
  return mockDrawerProps.mock.calls[mockDrawerProps.mock.calls.length - 1][0];
}

beforeEach(() => {
  mockReplace.mockReset();
  mockUseList.mockReset();
  mockUseList.mockImplementation(listResult);
  mockDrawerProps.mockReset();
  mockRescoreProps.mockReset();
  mockCan.mockReturnValue(true);
});

describe('TracesClient re-score', () => {
  const rescoreButton = () =>
    screen.queryByRole('button', { name: 'Re-score traces' });

  it('opens the dialog on the active project and the filters it can take', () => {
    render(
      <TracesClient
        initialFilters={{
          timeRange: 'all',
          environment: 'production',
          testRunId: 'run-3',
          endpointId: 'ep-1',
        }}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: 'Re-score traces' }));

    const { request, scopeNote } = mockRescoreProps.mock.calls[0][0];
    expect(request).toEqual({
      project_id: 'proj-1',
      environment: 'production',
      test_run_id: 'run-3',
    });
    expect(scopeNote).toBe(
      'Takes the newest traces matching this project, environment production and the test run. ' +
        "It doesn't apply the endpoint filter."
    );
  });

  it('re-scores the traces ticked in the list, and starts on that scope', () => {
    render(<TracesClient />);

    fireEvent.click(screen.getByRole('button', { name: 'tick two traces' }));
    fireEvent.click(screen.getByRole('button', { name: 'Re-score traces' }));

    const props = mockRescoreProps.mock.calls[0][0];
    expect(props.scope).toBe('selected');
    expect(props.selectedCount).toBe(2);
    expect(props.request).toEqual({
      project_id: 'proj-1',
      trace_ids: ['trace-9', 'trace-8'],
    });
  });

  it('hides the tick boxes until the toolbar switch asks for them', () => {
    render(<TracesClient />);

    expect(screen.getByTestId('traces-table')).toHaveAttribute(
      'data-selectable',
      'false'
    );

    fireEvent.click(screen.getByRole('switch', { name: 'Select traces' }));

    expect(screen.getByTestId('traces-table')).toHaveAttribute(
      'data-selectable',
      'true'
    );
  });

  it('offers the switch only where a re-score is on offer', () => {
    const { rerender } = render(<TracesClient />);

    expect(
      screen.getByRole('switch', { name: 'Select traces' })
    ).toBeInTheDocument();

    mockCan.mockReturnValue(false);
    rerender(<TracesClient />);

    expect(screen.queryByRole('switch', { name: 'Select traces' })).toBeNull();
    expect(screen.getByTestId('traces-table')).toHaveAttribute(
      'data-selectable',
      'false'
    );
  });

  it('drops the ticked rows when the switch goes off', () => {
    render(<TracesClient />);

    const toggle = screen.getByRole('switch', { name: 'Select traces' });
    fireEvent.click(toggle);
    fireEvent.click(screen.getByRole('button', { name: 'tick two traces' }));
    // Switching off hides the column, so a selection left behind would scope the
    // next re-score to rows nobody can see.
    fireEvent.click(toggle);
    fireEvent.click(screen.getByRole('button', { name: 'Re-score traces' }));

    const props = mockRescoreProps.mock.calls[0][0];
    expect(props.scope).toBe('filters');
    expect(props.selectedCount).toBe(0);
  });

  it('is offered only with permission to update traces', () => {
    mockCan.mockReturnValue(false);
    render(<TracesClient />);

    expect(rescoreButton()).toBeNull();
  });

  it('is not offered on a project other than the active one', () => {
    render(
      <TracesClient
        initialFilters={{ timeRange: 'all', projectId: 'proj-2' }}
      />
    );

    expect(rescoreButton()).toBeNull();
  });

  it("is not offered on a run's traces", () => {
    render(<TracesClient fixedTestRunId="run-1" />);

    expect(rescoreButton()).toBeNull();
  });
});

describe('TracesClient view switch', () => {
  it('starts on traces and fetches only traces', () => {
    render(<TracesClient />);

    expect(screen.getByText('trace row')).toBeInTheDocument();
    expect(enabledLists()).toEqual(['traces']);
    expect(mockReplace).not.toHaveBeenCalled();
  });

  it('switches to spans, fetches spans and writes the view to the URL', () => {
    render(<TracesClient />);

    fireEvent.click(screen.getByRole('button', { name: 'Spans' }));

    expect(screen.getByText('span row')).toBeInTheDocument();
    expect(enabledLists()).toEqual(['spans']);
    expect(mockReplace).toHaveBeenLastCalledWith('/traces?view=spans', {
      scroll: false,
    });
  });

  it('opens on the view and filters it was given', () => {
    render(
      <TracesClient
        initialView="spans"
        initialFilters={{ timeRange: 'all', spanTypes: ['tool.invoke'] }}
      />
    );

    expect(screen.getByText('span row')).toBeInTheDocument();
    const spansCall = mockUseList.mock.calls.find(
      ([descriptor]) => descriptor.resource === 'spans'
    );
    expect(spansCall?.[1].filters.spanTypes).toEqual(['tool.invoke']);
  });

  it('keeps the URL alone on a test run', () => {
    render(<TracesClient fixedTestRunId="run-1" />);

    fireEvent.click(screen.getByRole('button', { name: 'Spans' }));

    expect(screen.getByText('span row')).toBeInTheDocument();
    expect(mockReplace).not.toHaveBeenCalled();
  });
});

describe('TracesClient opened from a metric target', () => {
  const target = JSON.stringify({ on: 'tool_call', name: 'issue_refund' });

  it('keeps the target and metric in the URL and clears both on removal', () => {
    render(
      <TracesClient
        initialView="spans"
        initialFromMetric="metric-1"
        initialFilters={{
          timeRange: 'all',
          environment: 'production',
          target,
        }}
      />
    );

    const expected = new URLSearchParams();
    expected.set('view', 'spans');
    expected.set('environment', 'production');
    expected.set('target', target);
    expected.set('from_metric', 'metric-1');
    expect(mockReplace).toHaveBeenLastCalledWith(
      `/traces?${expected.toString()}`,
      { scroll: false }
    );

    fireEvent.click(screen.getByRole('button', { name: 'remove target' }));

    expect(mockReplace).toHaveBeenLastCalledWith(
      '/traces?view=spans&environment=production',
      { scroll: false }
    );
  });

  it('shows the chip for a target without a metric', () => {
    render(
      <TracesClient
        initialView="spans"
        initialFilters={{ timeRange: 'all', target }}
      />
    );

    expect(
      screen.getByRole('button', { name: 'remove target' })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'show spans' })
    ).not.toBeInTheDocument();
  });

  it('in the traces view, marks the target as the spans view’s and switches there', () => {
    render(
      <TracesClient
        initialView="traces"
        initialFilters={{ timeRange: 'all', target }}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: 'show spans' }));

    expect(mockReplace).toHaveBeenLastCalledWith(
      expect.stringContaining('view=spans'),
      { scroll: false }
    );
  });
});

describe('TracesClient row click', () => {
  it('opens the drawer on the clicked span', () => {
    render(<TracesClient initialView="spans" />);

    fireEvent.click(screen.getByText('span row'));

    expect(lastDrawerProps()).toEqual(
      expect.objectContaining({
        open: true,
        traceId: 'trace-1',
        projectId: 'proj-1',
        initialSpanId: 'span-7',
      })
    );
  });

  it('opens a trace on its root, with no span picked', () => {
    render(<TracesClient />);

    fireEvent.click(screen.getByText('trace row'));

    expect(lastDrawerProps()).toEqual(
      expect.objectContaining({
        open: true,
        traceId: 'trace-9',
        initialSpanId: undefined,
      })
    );
  });
});

describe('TracesClient as a loading view', () => {
  const loadingView = () =>
    render(
      <SkeletonMode>
        <TracesClient />
      </SkeletonMode>
    );

  it('draws the traces of an earlier visit, inert, and fetches nothing', () => {
    mockUseList.mockImplementation(descriptor => ({
      ...listResult(),
      fromCache: descriptor.resource === 'traces',
    }));

    loadingView();

    const table = screen.getByTestId('traces-table');
    expect(table).toHaveAttribute('data-loading', 'false');
    expect(table.closest('[inert]')).not.toBeNull();
    expect(enabledLists()).toEqual([]);
  });

  it('draws the grid loading without a cached page', () => {
    loadingView();

    const table = screen.getByTestId('traces-table');
    expect(table).toHaveAttribute('data-loading', 'true');
    expect(table.closest('[inert]')).toBeNull();
  });
});
