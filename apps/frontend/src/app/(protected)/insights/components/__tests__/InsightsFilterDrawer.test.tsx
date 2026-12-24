import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import InsightsFilterDrawer, {
  EMPTY_INSIGHTS_DRAWER_FILTERS,
  countActiveInsightsDrawerFilters,
} from '../InsightsFilterDrawer';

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
