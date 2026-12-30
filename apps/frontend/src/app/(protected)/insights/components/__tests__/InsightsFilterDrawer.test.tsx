import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import InsightsFilterDrawer, {
  EMPTY_INSIGHTS_DRAWER_FILTERS,
  countActiveInsightsDrawerFilters,
} from '../InsightsFilterDrawer';
import { DEFAULT_INSIGHTS_FILTERS } from '../../types';

jest.mock('next-auth/react', () => ({
  useSession: () => ({ status: 'authenticated' }),
}));
jest.mock('@/hooks/useLookups', () => ({
  useRunTestSets: () => ({ data: [{ id: 'set', name: 'Safety' }] }),
  useStatuses: () => ({ data: [] }),
  useTags: () => ({ data: [] }),
}));
jest.mock(
  '@/app/(protected)/requirements/components/requirement-lookups',
  () => ({
    useRequirementImpacts: () => ({ data: [] }),
  })
);
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestRunsClient: () => ({ getTestRuns: jest.fn().mockResolvedValue([]) }),
  })),
}));

it('applies test sets and discovered environments as two filters', async () => {
  const user = userEvent.setup();
  const onApply = jest.fn();
  render(
    <InsightsFilterDrawer
      open
      scope="spans"
      onClose={jest.fn()}
      filters={EMPTY_INSIGHTS_DRAWER_FILTERS}
      projectEndpoints={[]}
      endpointsLoading={false}
      requirementOptions={[]}
      environmentOptions={['qa', 'production']}
      onApply={onApply}
    />
  );
  await user.click(screen.getByRole('combobox', { name: 'Test sets' }));
  await user.click(await screen.findByRole('option', { name: 'Safety' }));
  await user.click(screen.getByRole('combobox', { name: 'Environments' }));
  expect(
    screen.getByRole('option', { name: 'production' })
  ).toBeInTheDocument();
  await user.click(screen.getByRole('option', { name: 'qa' }));
  await user.click(screen.getByRole('button', { name: 'Apply' }));
  const applied = onApply.mock.calls[0][0];
  expect(applied).toMatchObject({ testSetIds: ['set'], environments: ['qa'] });
  expect(countActiveInsightsDrawerFilters(applied)).toBe(1);
  expect(countActiveInsightsDrawerFilters(applied, 'spans')).toBe(2);
});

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
