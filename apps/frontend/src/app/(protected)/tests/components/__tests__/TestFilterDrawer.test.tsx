import React from 'react';
import { render, screen, fireEvent } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import TestFilterDrawer, { EMPTY_TEST_FILTERS } from '../TestFilterDrawer';

jest.mock('@/hooks/useLookups', () => ({
  useTestFacets: () => ({ data: undefined, isLoading: false }),
}));

// Axe over a whole drawer is slow on a loaded runner.
jest.setTimeout(30000);

describe('TestFilterDrawer', () => {
  it('filters by whether a test has a simulation, with no axe violations', async () => {
    const onApply = jest.fn();
    const { baseElement } = render(
      <TestFilterDrawer
        open
        onClose={jest.fn()}
        filters={EMPTY_TEST_FILTERS}
        onApply={onApply}
      />
    );
    const simulated = screen.getByRole('button', { name: 'Simulated' });
    expect(simulated).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(simulated);
    expect(simulated).toHaveAttribute('aria-pressed', 'true');
    expect(await axe(baseElement)).toHaveNoViolations();

    fireEvent.click(screen.getByRole('button', { name: /apply/i }));
    expect(onApply).toHaveBeenCalledWith(
      expect.objectContaining({ simulation: 'has' })
    );
  });
});
