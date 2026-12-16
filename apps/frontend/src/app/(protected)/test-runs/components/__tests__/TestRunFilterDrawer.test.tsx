import React from 'react';
import { render, screen } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import TestRunFilterDrawer, {
  EMPTY_TEST_RUN_FILTERS,
} from '../TestRunFilterDrawer';

jest.mock('@/hooks/useLookups', () => {
  const none = () => ({ data: [], isLoading: false });
  return {
    useEndpoints: none,
    useRunTestSets: none,
    useTags: none,
    useUsers: none,
  };
});

describe('TestRunFilterDrawer', () => {
  it('offers Batches as a run type, and picking it again clears it', async () => {
    const onApply = jest.fn();
    render(
      <TestRunFilterDrawer
        open
        onClose={jest.fn()}
        filters={EMPTY_TEST_RUN_FILTERS}
        onApply={onApply}
      />
    );

    await userEvent.click(screen.getByRole('button', { name: 'Batches' }));
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(onApply).toHaveBeenLastCalledWith(
      expect.objectContaining({ runKind: 'batches' })
    );

    await userEvent.click(screen.getByRole('button', { name: 'Batches' }));
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(onApply).toHaveBeenLastCalledWith(
      expect.objectContaining({ runKind: 'all' })
    );
  });
});
