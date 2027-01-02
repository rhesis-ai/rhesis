import React from 'react';
import { render, screen, within } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import MetricsDirectoryTab, { type FilterState } from '../MetricsDirectoryTab';

const mockPush = jest.fn();
jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush, replace: jest.fn() }),
  usePathname: () => '/metrics',
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: null, status: 'authenticated' }),
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));

jest.mock('@/contexts/FeaturesContext', () => ({
  useCodeRunnerEnabled: () => true,
}));

jest.mock('@/components/common/Can', () => ({
  useCan: () => true,
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));

const NO_FILTERS: FilterState = {
  search: '',
  backend: [],
  type: [],
  scoreType: [],
  target: [],
  savedTarget: [],
  requirement: '',
};

function renderEmpty() {
  render(
    <MetricsDirectoryTab
      organizationId="00000000-0000-0000-0000-000000000000"
      metrics={[]}
      totalCount={0}
      page={0}
      rowsPerPage={25}
      onPageChange={jest.fn()}
      onRowsPerPageChange={jest.fn()}
      onRefresh={jest.fn()}
      filters={NO_FILTERS}
      filterOptions={{
        backend: [],
        type: [],
        scoreType: [],
        target: [],
        savedTarget: [],
        requirement: [],
      }}
      isLoading={false}
      error={null}
      setFilters={jest.fn()}
      sort="name"
      onSortChange={jest.fn()}
      setMetrics={jest.fn()}
    />
  );
}

describe('MetricsDirectoryTab without metrics', () => {
  beforeEach(() => mockPush.mockClear());

  it.each([
    ['LLM-as-a-Judge', 'custom-prompt'],
    ['Rule-based check', 'rule'],
    ['Custom code', 'custom-code'],
  ])('offers %s from the empty page', async (label, type) => {
    renderEmpty();
    // The first is the page's add button, the last the empty page's own.
    const buttons = screen.getAllByRole('button', { name: 'Create metric' });
    expect(buttons).toHaveLength(2);
    await userEvent.click(buttons[1]);

    expect(mockPush).not.toHaveBeenCalled();
    const menu = screen.getByRole('menu');
    expect(within(menu).getAllByRole('menuitem')).toHaveLength(3);
    await userEvent.click(within(menu).getByRole('menuitem', { name: label }));
    expect(mockPush).toHaveBeenCalledWith(`/metrics/new?type=${type}`);
  });
});
