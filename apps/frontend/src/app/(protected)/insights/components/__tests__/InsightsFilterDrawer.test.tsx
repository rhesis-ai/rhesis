import React from 'react';
import { render, screen, fireEvent } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import InsightsFilterDrawer, {
  countActiveInsightsDrawerFilters,
  EMPTY_INSIGHTS_DRAWER_FILTERS,
  type InsightsDrawerFilters,
} from '../InsightsFilterDrawer';
import { SPAN_SOURCE, type SpanSource } from '../../utils/span-insights';

jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: null, status: 'unauthenticated' }),
}));

jest.mock('@/hooks/useLookups', () => ({
  useStatuses: () => ({ data: [] }),
  useTags: () => ({ data: [], isLoading: false }),
}));

jest.mock(
  '@/app/(protected)/requirements/components/requirement-lookups',
  () => ({ useRequirementImpacts: () => ({ data: [] }) })
);

jest.mock('../../utils/requirement-insights-utils', () => ({
  fetchTestRunsForEndpoint: jest.fn().mockResolvedValue([]),
}));

function renderDrawer(
  props: {
    filters?: InsightsDrawerFilters;
    turnOptions?: number[];
    scope?: 'requirements' | 'spans';
    spanSource?: SpanSource;
    onSpanSourceChange?: (source: SpanSource) => void;
  } = {}
) {
  const onApply = jest.fn();
  render(
    <InsightsFilterDrawer
      open
      onClose={jest.fn()}
      filters={props.filters ?? EMPTY_INSIGHTS_DRAWER_FILTERS}
      projectEndpoints={[]}
      endpointsLoading={false}
      requirementOptions={[]}
      turnOptions={props.turnOptions ?? [1, 2, 3]}
      onApply={onApply}
      scope={props.scope}
      spanSource={props.spanSource}
      onSpanSourceChange={props.onSpanSourceChange}
    />
  );
  return onApply;
}

describe('InsightsFilterDrawer how the tests run', () => {
  it('applies an unchecked facet as a filter on the other one', () => {
    const onApply = renderDrawer();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Simulated' }));
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(onApply).toHaveBeenCalledWith(
      expect.objectContaining({ facets: ['scripted'], sentTurns: null })
    );
  });

  it('applies the turn counts left checked', () => {
    const onApply = renderDrawer();
    fireEvent.click(screen.getByRole('checkbox', { name: '1 turn' }));
    fireEvent.click(screen.getByRole('checkbox', { name: '3 turns' }));
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(onApply).toHaveBeenCalledWith(
      expect.objectContaining({ sentTurns: ['2'] })
    );
  });

  it('goes back to no filter once every box is checked again', () => {
    const onApply = renderDrawer({
      filters: { ...EMPTY_INSIGHTS_DRAWER_FILTERS, sentTurns: ['2'] },
    });
    fireEvent.click(screen.getByRole('checkbox', { name: '1 turn' }));
    fireEvent.click(screen.getByRole('checkbox', { name: '3 turns' }));
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(onApply).toHaveBeenCalledWith(
      expect.objectContaining({ sentTurns: null })
    );
  });

  it('hides the turn counts when the runs send only one', () => {
    renderDrawer({ turnOptions: [0] });
    expect(
      screen.queryByRole('checkbox', { name: 'No written turns' })
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole('checkbox', { name: 'Scripted' })
    ).toBeInTheDocument();
  });

  it('leaves both out of the span view', () => {
    renderDrawer({ scope: 'spans' });
    expect(
      screen.queryByRole('checkbox', { name: 'Scripted' })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('checkbox', { name: '1 turn' })
    ).not.toBeInTheDocument();
  });

  it('counts each as one active filter, on the requirement view only', () => {
    const filters = {
      ...EMPTY_INSIGHTS_DRAWER_FILTERS,
      facets: ['simulated'],
      sentTurns: ['1', '2'],
    };
    expect(countActiveInsightsDrawerFilters(filters)).toBe(2);
    expect(countActiveInsightsDrawerFilters(filters, 'spans')).toBe(0);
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
      spanSource: SPAN_SOURCE.PRODUCTION,
      onSpanSourceChange,
    });

    expect(screen.getByText('Results from')).toBeInTheDocument();
    // Reset drops the drawer's draft; Apply commits it, as for every filter here.
    await user.click(screen.getByRole('button', { name: 'Reset' }));
    await user.click(screen.getByRole('button', { name: /^Apply/ }));

    expect(onSpanSourceChange).toHaveBeenCalledWith(SPAN_SOURCE.BOTH);
  });
});
