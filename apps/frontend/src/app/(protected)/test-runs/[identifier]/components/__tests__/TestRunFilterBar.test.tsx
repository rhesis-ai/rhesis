import React from 'react';
import { render, screen, fireEvent, within } from '@/test-utils';
import '@testing-library/jest-dom';
import TestRunFilterBar, {
  type FilterState,
  type StatusFilter,
} from '../TestRunFilterBar';

function makeFilter(statusFilter: StatusFilter = 'all'): FilterState {
  return {
    searchQuery: '',
    statusFilter,
    selectedRequirements: [],
    overruleFilter: 'all',
    metricFilters: {},
    commentFilter: 'all',
    commentCountRange: { min: 0, max: 0 },
    taskFilter: 'all',
    taskCountRange: { min: 0, max: 0 },
    trialsFilter: 'all',
  };
}

function renderBar(statusFilter?: StatusFilter, hasTrials?: boolean) {
  const onFilterChange = jest.fn();
  render(
    <TestRunFilterBar
      filter={makeFilter(statusFilter)}
      onFilterChange={onFilterChange}
      availableRequirements={[]}
      availableMetrics={[]}
      onDownload={jest.fn()}
      onCompare={jest.fn()}
      totalTests={0}
      filteredTests={0}
      variant="linkedEntities"
      hideViewModeToggle
      hasTrials={hasTrials}
    />
  );
  return onFilterChange;
}

/** Opens the drawer, picks a chip of its first section and applies. */
function chooseInDrawer(label: string) {
  fireEvent.click(screen.getByRole('button', { name: /filter/i }));
  const drawer = within(screen.getByRole('dialog'));
  fireEvent.click(drawer.getAllByRole('button', { name: label })[0]);
  fireEvent.click(drawer.getByRole('button', { name: /apply/i }));
}

describe('TestRunFilterBar status filter', () => {
  it('keeps the rarely used filters out of the bar', () => {
    renderBar();
    expect(screen.getByRole('button', { name: 'Failed' })).toBeInTheDocument();
    // By role, because the closed drawer stays mounted but hidden.
    for (const name of ['Inconclusive', 'Not applicable']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
    }
  });

  it.each([
    ['failed', 'Inconclusive', 'inconclusive'],
    ['all', 'Not applicable', 'not_applicable'],
    ['not_applicable', 'All', 'all'],
    ['all', 'Failed', 'failed'],
  ] as const)('from %s, %s in the drawer gives %s', (from, label, to) => {
    const onFilterChange = renderBar(from);
    chooseInDrawer(label);
    expect(onFilterChange).toHaveBeenCalledWith(
      expect.objectContaining({ statusFilter: to })
    );
  });
});

describe('the filter for mixed trials', () => {
  it('sits in the drawer of a run with trials', () => {
    const onFilterChange = renderBar('all', true);
    chooseInDrawer('Mixed results');
    expect(onFilterChange).toHaveBeenCalledWith(
      expect.objectContaining({ trialsFilter: 'mixed' })
    );
  });

  it('is not there without trials', () => {
    renderBar();
    fireEvent.click(screen.getByRole('button', { name: /filter/i }));
    expect(
      screen.queryByRole('button', { name: 'Mixed results' })
    ).not.toBeInTheDocument();
  });
});
