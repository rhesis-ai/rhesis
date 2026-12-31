import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import { DEFAULT_INSIGHTS_FILTERS } from '../../types';

jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: { session_token: 't' }, status: 'authenticated' }),
}));

const mockGetTestRuns = jest.fn();
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestRunsClient: () => ({ getTestRuns: mockGetTestRuns }),
  })),
}));

import InsightsFilterDrawer, {
  countActiveInsightsDrawerFilters,
} from '../InsightsFilterDrawer';

function renderDrawer(props: Record<string, unknown> = {}) {
  const defaults = {
    open: true,
    onClose: jest.fn(),
    filters: DEFAULT_INSIGHTS_FILTERS,
    // The source section does not read endpoints, so none are needed here.
    projectEndpoints: [],
    endpointsLoading: false,
    requirementOptions: [],
    onApply: jest.fn(),
  };
  return render(<InsightsFilterDrawer {...defaults} {...props} />);
}

const RUNS = [
  { id: 'run-1', name: 'brave-otter' },
  { id: 'run-2', name: 'calm-heron' },
];

/** Answers like the backend: by id, by search term, or everything. */
function answerRuns(inScope = RUNS) {
  mockGetTestRuns.mockImplementation(({ filter }: { filter: string }) => {
    const term = filter.match(/contains\(tolower\(name\),tolower\('(.+?)'\)/);
    const data = inScope.filter(
      run =>
        (!filter.includes('(id eq') || filter.includes(`(id eq '${run.id}'`)) &&
        (!term || run.name.includes(term[1]))
    );
    return Promise.resolve({ data, pagination: { totalCount: 5000 } });
  });
}

const FILTERS = { ...DEFAULT_INSIGHTS_FILTERS, endpointId: 'ep-1' };

beforeEach(() => {
  mockGetTestRuns.mockReset();
  answerRuns();
});

describe('InsightsFilterDrawer test runs', () => {
  it('finds a run by name and applies it', async () => {
    const user = userEvent.setup();
    const onApply = jest.fn();
    renderDrawer({ filters: FILTERS, onApply });
    const field = screen.getByRole('combobox', { name: 'Test runs' });

    expect(field).toHaveAttribute('placeholder', 'All runs');
    expect(
      await screen.findByText(/5,000 runs\. Search by run or test set name/)
    ).toBeVisible();
    await user.type(field, 'heron');
    await waitFor(() =>
      expect(screen.queryByText('brave-otter')).not.toBeInTheDocument()
    );
    await user.click(await screen.findByRole('option', { name: 'calm-heron' }));
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: /^Apply/ }));

    expect(onApply).toHaveBeenCalledWith(
      expect.objectContaining({ testRunIds: ['run-2'] })
    );
  });

  it('lists a run that finished since the drawer was last open', async () => {
    const user = userEvent.setup();
    // Caches like the app does.
    const client = new QueryClient({
      defaultOptions: { queries: { staleTime: 5 * 60_000 } },
    });
    const drawer = (open: boolean) => (
      <QueryClientProvider client={client}>
        <InsightsFilterDrawer
          open={open}
          onClose={jest.fn()}
          filters={FILTERS}
          projectEndpoints={[]}
          endpointsLoading={false}
          requirementOptions={[]}
          onApply={jest.fn()}
        />
      </QueryClientProvider>
    );
    answerRuns([RUNS[0]]);
    const { rerender } = render(drawer(true));
    await screen.findByText(/5,000 runs/);
    rerender(drawer(false));
    answerRuns(RUNS);
    rerender(drawer(true));
    await user.click(
      await screen.findByRole('combobox', { name: 'Test runs' })
    );

    expect(
      await screen.findByRole('option', { name: 'calm-heron' })
    ).toBeInTheDocument();
  });

  it('shows the names of runs picked earlier', async () => {
    renderDrawer({ filters: { ...FILTERS, testRunIds: ['run-1'] } });
    expect(await screen.findByText('brave-otter')).toBeInTheDocument();
  });

  it('drops picked runs that are no longer in scope', async () => {
    answerRuns([RUNS[1]]);
    const user = userEvent.setup();
    const onApply = jest.fn();
    renderDrawer({ filters: { ...FILTERS, testRunIds: ['run-1'] }, onApply });

    await waitFor(() =>
      expect(
        screen.getByRole('combobox', { name: 'Test runs' })
      ).toHaveAttribute('placeholder', 'All runs')
    );
    await user.click(screen.getByRole('button', { name: /^Apply/ }));

    expect(onApply).toHaveBeenCalledWith(
      expect.objectContaining({ testRunIds: [] })
    );
  });

  it('keeps picked runs when the lookup fails', async () => {
    mockGetTestRuns.mockRejectedValue(new Error('offline'));
    const user = userEvent.setup();
    const onApply = jest.fn();
    renderDrawer({ filters: { ...FILTERS, testRunIds: ['run-1'] }, onApply });
    await waitFor(() => expect(mockGetTestRuns).toHaveBeenCalled());
    await user.click(screen.getByRole('button', { name: /^Apply/ }));

    expect(onApply).toHaveBeenCalledWith(
      expect.objectContaining({ testRunIds: ['run-1'] })
    );
  });
});

describe('InsightsFilterDrawer span source', () => {
  it('offers the source only on the span tab', () => {
    renderDrawer({ scope: 'requirements' });
    expect(screen.queryByText('Results from')).not.toBeInTheDocument();
  });

  it('resets the source back to counting both', async () => {
    const user = userEvent.setup();
    const onSpanSourceChange = jest.fn();
    renderDrawer({
      scope: 'spans',
      spanSource: 'production',
      onSpanSourceChange,
    });

    expect(screen.getByText('Results from')).toBeInTheDocument();
    // Reset drops the drawer's draft; Apply commits it, as for every filter here.
    await user.click(screen.getByRole('button', { name: 'Reset' }));
    await user.click(screen.getByRole('button', { name: /^Apply/ }));

    expect(onSpanSourceChange).toHaveBeenCalledWith('both');
  });
});

describe('InsightsFilterDrawer development runs', () => {
  it.each(['requirements', 'spans'] as const)(
    'can include them in the %s view, and counts that as a filter',
    async scope => {
      const user = userEvent.setup();
      const onApply = jest.fn();
      renderDrawer({ filters: FILTERS, onApply, scope });

      const box = screen.getByRole('checkbox', {
        name: 'Include development runs',
      });
      expect(box).not.toBeChecked();
      await user.click(box);
      await user.click(screen.getByRole('button', { name: /apply/i }));

      const applied = onApply.mock.calls[0][0];
      expect(applied.includeDevRuns).toBe(true);
      expect(countActiveInsightsDrawerFilters(applied, scope)).toBe(
        countActiveInsightsDrawerFilters(FILTERS, scope) + 1
      );
    }
  );
});
