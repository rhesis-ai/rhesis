import React from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { axe } from 'jest-axe';
import SpanInsightsView from '../SpanInsightsView';
import { DEFAULT_INSIGHTS_FILTERS } from '../../types';
import { useSpanInsightsData } from '../../hooks/useSpanInsightsData';
import { chunkIntoRows } from '../insights-grid';
import {
  SPAN_GROUP,
  SPAN_SOURCE,
  type SpanGroup,
  type SpanSource,
} from '../../utils/span-insights';
import type { InsightsQueryRequest } from '@/utils/api-client/interfaces/insights';

const mockGetInsightsQuery = jest.fn();
const mockPush = jest.fn();

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush }),
}));

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getInsightsClient: () => ({ getInsightsQuery: mockGetInsightsQuery }),
  })),
}));

/** The three queries the view now sends together. */
function answer(request: InsightsQueryRequest) {
  const by = request.breakdown?.group_by?.[0] ?? 'span_name';
  return {
    summary: { rows: [{ passed: 5, failed: 3, not_applicable: 2 }] },
    breakdown: {
      rows: [
        { [by]: `${by}-a`, passed: 1, failed: 3, not_applicable: 0 },
        { [by]: `${by}-b`, passed: 4, failed: 0, not_applicable: 2 },
      ],
    },
    metrics: {
      rows: [
        { [by]: `${by}-a`, metric: 'Refund Policy', passed: 1, failed: 3 },
        { [by]: `${by}-b`, metric: 'Grounded', passed: 4, failed: 0 },
      ],
    },
  };
}

const FILTERS = { ...DEFAULT_INSIGHTS_FILTERS, endpointId: 'endpoint-1' };
const mockRowToggle = jest.fn();

interface ViewOptions {
  groupBy?: SpanGroup;
  source?: SpanSource;
  /** Which groups the toolbar's search leaves in the list. */
  search?: string;
  expandedRows?: number[];
}

/** The view with its data, as the page puts them together. */
function View({
  groupBy = SPAN_GROUP.SPAN_NAME,
  source = SPAN_SOURCE.TESTS,
  search = '',
  expandedRows = [0],
}: ViewOptions) {
  const insights = useSpanInsightsData({
    filters: FILTERS,
    source,
    groupBy,
    enabled: true,
  });
  return (
    <SpanInsightsView
      insights={insights}
      itemRows={chunkIntoRows(
        insights.items.filter(item => item.name.includes(search))
      )}
      expandedRows={new Set(expandedRows)}
      onRowToggle={mockRowToggle}
      groupBy={groupBy}
      source={source}
    />
  );
}

function renderView(options: ViewOptions = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <View {...options} />
    </QueryClientProvider>
  );
}

describe('SpanInsightsView', () => {
  beforeEach(() => {
    mockGetInsightsQuery.mockReset();
    mockRowToggle.mockReset();
    mockGetInsightsQuery.mockImplementation(
      async (request: InsightsQueryRequest) => answer(request)
    );
  });

  it('shows the pass rate across every unit above the groups', async () => {
    renderView();
    await screen.findByRole('list', { name: 'By span name, row 1' });
    // 5 passed of the 8 that reached a verdict; the 2 not applicable don't count.
    expect(await screen.findByText('62.5%')).toBeInTheDocument();
  });

  it('shows no data, not 0%, when no unit was judged', async () => {
    const none = { passed: 0, failed: 0, not_applicable: 2 };
    mockGetInsightsQuery.mockResolvedValue({
      summary: { rows: [none] },
      breakdown: { rows: [{ span_name: 'lookup', ...none }] },
      metrics: { rows: [{ span_name: 'lookup', metric: 'Grounded', ...none }] },
    });
    renderView();
    const list = await screen.findByRole('list', {
      name: 'By span name, row 1',
    });
    expect(list).toHaveTextContent('None judged');
    expect(screen.getByText('No data')).toBeInTheDocument();
    expect(screen.queryByText(/%/)).not.toBeInTheDocument();
  });

  it('breaks down by span name, worst first, with the metrics in each', async () => {
    renderView();
    const list = await screen.findByRole('list', {
      name: 'By span name, row 1',
    });
    const rows = within(list).getAllByRole('listitem');
    expect(rows[0]).toHaveTextContent('span_name-a');
    expect(rows[0]).toHaveTextContent('1 of 4 passed');
    // Metric is a breakdown inside the card, not a filter above it.
    expect(rows[0]).toHaveTextContent('Metrics');
    expect(rows[0]).toHaveTextContent('Refund Policy');
    expect(rows[1]).toHaveTextContent('2 not applicable');
    expect(rows[1]).toHaveTextContent('Grounded');
  });

  it('hides the metrics of a closed row, and asks to open it', async () => {
    const { container } = renderView({ expandedRows: [] });
    const list = await screen.findByRole('list', {
      name: 'By span name, row 1',
    });
    expect(list).toHaveTextContent('1 of 4 passed');
    expect(list).not.toHaveTextContent('Refund Policy');

    const toggle = screen.getByRole('button', { name: 'Expand row' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await userEvent.setup().click(toggle);
    expect(mockRowToggle).toHaveBeenCalledWith(0);
    expect(await axe(container)).toHaveNoViolations();
  });

  it('gives each row of three cards its own toggle', async () => {
    const names = ['a', 'b', 'c', 'd'];
    mockGetInsightsQuery.mockResolvedValue({
      summary: { rows: [{ passed: 4, failed: 0 }] },
      breakdown: {
        rows: names.map(n => ({ span_name: n, passed: 1, failed: 0 })),
      },
      metrics: {
        rows: names.map(n => ({
          span_name: n,
          metric: `Metric ${n}`,
          passed: 1,
          failed: 0,
        })),
      },
    });
    renderView({ expandedRows: [1] });
    const second = await screen.findByRole('list', {
      name: 'By span name, row 2',
    });
    expect(second).toHaveTextContent('Metric d');
    expect(screen.queryByText('Metric a')).not.toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Expand row' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Collapse row' })
    ).toBeInTheDocument();
  });

  it('has no toggle for a row without metrics', async () => {
    mockGetInsightsQuery.mockResolvedValue({
      summary: { rows: [{ passed: 1, failed: 0 }] },
      breakdown: { rows: [{ span_name: 'lookup', passed: 1, failed: 0 }] },
      metrics: { rows: [] },
    });
    renderView();
    await screen.findByRole('list', { name: 'By span name, row 1' });
    expect(
      screen.queryByRole('button', { name: /row/ })
    ).not.toBeInTheDocument();
  });

  it('has no metric picker, because metric is a breakdown', async () => {
    renderView();
    await screen.findByRole('list', { name: 'By span name, row 1' });
    expect(screen.queryByLabelText('Metric')).not.toBeInTheDocument();
  });

  it('leaves the source to the page, and queries with the one it is given', async () => {
    renderView({ source: SPAN_SOURCE.PRODUCTION });
    await screen.findByRole('list', { name: 'By span name, row 1' });
    expect(
      screen.queryByRole('group', { name: 'Results from' })
    ).not.toBeInTheDocument();
    const sent = mockGetInsightsQuery.mock.calls.at(-1)?.[0];
    expect(sent.summary?.filters).toMatchObject({ sources: ['trace'] });
  });

  it('breaks down by the dimension the toolbar picked', async () => {
    renderView({ groupBy: SPAN_GROUP.AGENT });
    const list = await screen.findByRole('list', { name: 'By agent, row 1' });
    expect(within(list).getAllByRole('listitem')[0]).toHaveTextContent(
      'agent-a'
    );
  });

  it('lists only the groups that the search left', async () => {
    renderView({ search: 'name-b' });
    const list = await screen.findByRole('list', {
      name: 'By span name, row 1',
    });
    const rows = within(list).getAllByRole('listitem');
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent('span_name-b');
  });

  it('explains an empty scope, with a way out', async () => {
    mockGetInsightsQuery.mockResolvedValue({
      summary: { rows: [] },
      breakdown: { rows: [] },
      metrics: { rows: [] },
    });
    const { container } = renderView();

    expect(
      await screen.findByText(/No metric judged single spans or turns/)
    ).toBeInTheDocument();

    await userEvent
      .setup()
      .click(screen.getByRole('button', { name: 'Go to Metrics' }));
    expect(mockPush).toHaveBeenCalledWith('/metrics');
    expect(await axe(container)).toHaveNoViolations();
  });

  it('tells a search that matched nothing apart from an empty scope', async () => {
    renderView({ search: 'nothing-like-this' });
    expect(
      await screen.findByText('Nothing matches your search')
    ).toBeInTheDocument();
  });

  it('has no axe violations', async () => {
    const { container } = renderView();
    await screen.findByRole('list', { name: 'By span name, row 1' });
    expect(await axe(container)).toHaveNoViolations();
  });
});
