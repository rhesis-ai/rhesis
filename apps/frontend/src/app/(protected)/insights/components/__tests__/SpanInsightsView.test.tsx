import React from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { axe } from 'jest-axe';
import SpanInsightsView from '../SpanInsightsView';
import { DEFAULT_INSIGHTS_FILTERS } from '../../types';
import { SPAN_GROUP, type SpanGroup } from '../../utils/span-insights';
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

function answer(request: InsightsQueryRequest) {
  if (request.metrics) {
    return {
      metrics: { rows: [{ metric: 'Refund Policy' }, { metric: 'Grounded' }] },
    };
  }
  const by = request.breakdown?.group_by?.[0] ?? 'span_name';
  return {
    breakdown: {
      rows: [
        { [by]: `${by}-a`, passed: 1, failed: 3, not_applicable: 0 },
        { [by]: `${by}-b`, passed: 4, failed: 0, not_applicable: 2 },
      ],
    },
  };
}

function renderView({
  groupBy = SPAN_GROUP.SPAN_NAME,
  searchQuery = '',
}: {
  groupBy?: SpanGroup;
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

  it('breaks the first per-unit metric down by span name, worst first', async () => {
    renderView();
    const list = await screen.findByRole('list', {
      name: 'Refund Policy by span name',
    });
    const rows = within(list).getAllByRole('listitem');
    expect(rows[0]).toHaveTextContent('span_name-a');
    expect(rows[0]).toHaveTextContent('1 of 4 passed');
    expect(rows[1]).toHaveTextContent('2 not applicable');
  });

  it('breaks down by the dimension the toolbar picked', async () => {
    renderView({ groupBy: SPAN_GROUP.AGENT });
    const list = await screen.findByRole('list', {
      name: 'Refund Policy by agent',
    });
    expect(within(list).getAllByRole('listitem')[0]).toHaveTextContent(
      'agent-a'
    );
  });

  it('narrows the listed groups by the search query', async () => {
    renderView({ searchQuery: 'name-b' });
    const list = await screen.findByRole('list', {
      name: 'Refund Policy by span name',
    });
    const rows = within(list).getAllByRole('listitem');
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent('span_name-b');
  });

  it('switches the source', async () => {
    const user = userEvent.setup();
    renderView();
    await screen.findByRole('list', { name: 'Refund Policy by span name' });

    await user.click(screen.getByRole('button', { name: 'Production' }));
    await screen.findByText(/only the time range narrows them/);
    const last = mockGetInsightsQuery.mock.calls.at(-1)?.[0];
    expect(last.breakdown?.filters ?? last.metrics?.filters).toMatchObject({
      sources: ['trace'],
    });
  });

  it('explains an empty scope, with a way out and no dead metric picker', async () => {
    mockGetInsightsQuery.mockResolvedValue({ metrics: { rows: [] } });
    const { container } = renderView();

    expect(
      await screen.findByText(/No metric judged single spans or turns/)
    ).toBeInTheDocument();
    expect(screen.queryByLabelText('Metric')).not.toBeInTheDocument();
    // The source switch stays: production results are only reachable through it.
    expect(
      screen.getByRole('group', { name: 'Results from' })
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
    await screen.findByRole('list', { name: 'Refund Policy by span name' });
    expect(await axe(container)).toHaveNoViolations();
  });
});
