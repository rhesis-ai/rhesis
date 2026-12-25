import React from 'react';
import { render, screen, fireEvent } from '@/test-utils';
import '@testing-library/jest-dom';
import TestRunDetailFilterDrawer, {
  EMPTY_TEST_RUN_DETAIL_DRAWER_FILTERS,
  countActiveTestRunDetailDrawerFilters,
  type TestRunDetailDrawerFilters,
} from '../TestRunDetailFilterDrawer';

function renderDrawer(
  availableMessageCounts: number[],
  filters: TestRunDetailDrawerFilters = EMPTY_TEST_RUN_DETAIL_DRAWER_FILTERS
) {
  const onApply = jest.fn();
  render(
    <TestRunDetailFilterDrawer
      open
      onClose={jest.fn()}
      filters={filters}
      availableRequirements={[]}
      availableMetrics={[]}
      availableMessageCounts={availableMessageCounts}
      onApply={onApply}
    />
  );
  return onApply;
}

describe('TestRunDetailFilterDrawer simulation section', () => {
  it('applies the picked simulation choice and message counts', () => {
    const onApply = renderDrawer([1, 2, 3]);
    fireEvent.click(screen.getByRole('button', { name: 'Has not' }));
    fireEvent.click(screen.getByRole('button', { name: '2 messages' }));
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(onApply).toHaveBeenCalledWith(
      expect.objectContaining({ simulation: 'has_not', messageCounts: [2] })
    );
  });

  it('marks the picked simulation choice as pressed and unpicks it on a second click', () => {
    renderDrawer([1]);
    const simulated = screen.getByRole('button', { name: 'Has' });
    fireEvent.click(simulated);
    expect(simulated).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(simulated);
    expect(simulated).toHaveAttribute('aria-pressed', 'false');
  });

  it('hides the message counts when every result sends the same number', () => {
    renderDrawer([1]);
    expect(
      screen.queryByRole('button', { name: '1 message' })
    ).not.toBeInTheDocument();
  });

  it('keeps a picked count on offer and names zero messages', () => {
    renderDrawer([0], {
      ...EMPTY_TEST_RUN_DETAIL_DRAWER_FILTERS,
      messageCounts: [4],
    });
    expect(
      screen.getByRole('button', { name: 'No written messages' })
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '4 messages' })).toHaveAttribute(
      'aria-pressed',
      'true'
    );
  });

  it('counts the simulation choice and the message counts as one filter each', () => {
    expect(
      countActiveTestRunDetailDrawerFilters({
        ...EMPTY_TEST_RUN_DETAIL_DRAWER_FILTERS,
        simulation: 'has',
        messageCounts: [1, 2],
      })
    ).toBe(2);
  });
});
