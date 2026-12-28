import React from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { axe } from 'jest-axe';
import SpanInsightsView from '../SpanInsightsView';
import { DEFAULT_INSIGHTS_FILTERS } from '../../types';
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

function renderView({
  groupBy = SPAN_GROUP.SPAN_NAME,
  source = SPAN_SOURCE.TESTS,
  searchQuery = '',
}: {
  groupBy?: SpanGroup;
  source?: SpanSource;
  searchQuery?: string;
} = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <SpanInsightsView
        filters={{ ...DEFAULT_INSIGHTS_FILTERS, endpointId: 'endpoint-1' }}
        groupBy={groupBy}
        source={source}
        searchQuery={searchQuery}
      />
    </QueryClientProvider>
  );
}

describe('SpanInsightsView', () => {
  beforeEach(() => {
    mockGetInsightsQuery.mockReset();
    mockGetInsightsQuery.mockImplementation(
      async (request: InsightsQueryRequest) => answer(request)
    );
  });

  it('shows the pass rate across every unit above the groups', async () => {
    renderView();
    await screen.findByRole('list', { name: 'By span name' });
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
    const list = await screen.findByRole('list', { name: 'By span name' });
    expect(list).toHaveTextContent('None judged');
    expect(screen.getByText('No data')).toBeInTheDocument();
    expect(screen.queryByText(/%/)).not.toBeInTheDocument();
  });

  it('breaks down by span name, worst first, with the metrics in each', async () => {
    renderView();
    const list = await screen.findByRole('list', { name: 'By span name' });
    const rows = within(list).getAllByRole('listitem');
    expect(rows[0]).toHaveTextContent('span_name-a');
    expect(rows[0]).toHaveTextContent('1 of 4 passed');
    // Metric is a breakdown inside the card, not a filter above it.
    expect(rows[0]).toHaveTextContent('Metrics');
    expect(rows[0]).toHaveTextContent('Refund Policy');
    expect(rows[1]).toHaveTextContent('2 not applicable');
    expect(rows[1]).toHaveTextContent('Grounded');
  });

  it('has no metric picker, because metric is a breakdown', async () => {
    renderView();
    await screen.findByRole('list', { name: 'By span name' });
    expect(screen.queryByLabelText('Metric')).not.toBeInTheDocument();
  });

  it('leaves the source to the page, and queries with the one it is given', async () => {
    renderView({ source: SPAN_SOURCE.PRODUCTION });
    await screen.findByRole('list', { name: 'By span name' });
    expect(
      screen.queryByRole('group', { name: 'Results from' })
    ).not.toBeInTheDocument();
    const sent = mockGetInsightsQuery.mock.calls.at(-1)?.[0];
    expect(sent.summary?.filters).toMatchObject({ sources: ['trace'] });
  });

  it('breaks down by the dimension the toolbar picked', async () => {
    renderView({ groupBy: SPAN_GROUP.AGENT });
    const list = await screen.findByRole('list', { name: 'By agent' });
    expect(within(list).getAllByRole('listitem')[0]).toHaveTextContent(
      'agent-a'
    );
  });

  it('narrows the listed groups by the search query', async () => {
    renderView({ searchQuery: 'name-b' });
    const list = await screen.findByRole('list', { name: 'By span name' });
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
    renderView({ searchQuery: 'nothing-like-this' });
    expect(
      await screen.findByText('Nothing matches your search')
    ).toBeInTheDocument();
  });

  it('has no axe violations', async () => {
    const { container } = renderView();
    await screen.findByRole('list', { name: 'By span name' });
    expect(await axe(container)).toHaveNoViolations();
  });
});
