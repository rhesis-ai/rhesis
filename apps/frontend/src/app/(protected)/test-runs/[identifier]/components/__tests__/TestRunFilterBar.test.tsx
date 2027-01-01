import React from 'react';
import { render, screen, fireEvent } from '@/test-utils';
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
  };
}

function renderBar(
  props: {
    statusFilter?: StatusFilter;
    hasInconclusive?: boolean;
    hasNotApplicable?: boolean;
  } = {}
) {
  const onFilterChange = jest.fn();
  render(
    <TestRunFilterBar
      filter={makeFilter(props.statusFilter)}
      onFilterChange={onFilterChange}
      availableRequirements={[]}
      availableMetrics={[]}
      onDownload={jest.fn()}
      onCompare={jest.fn()}
      totalTests={0}
      filteredTests={0}
      variant="linkedEntities"
      hideViewModeToggle
      hasInconclusive={props.hasInconclusive}
      hasNotApplicable={props.hasNotApplicable}
    />
  );
  return onFilterChange;
}

describe('TestRunFilterBar status filter', () => {
  it('offers Not applicable on its own when the run has some', () => {
    const onFilterChange = renderBar({ hasNotApplicable: true });
    expect(screen.queryByText('Inconclusive')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('Not applicable'));
    expect(onFilterChange).toHaveBeenCalledWith(
      expect.objectContaining({ statusFilter: 'not_applicable' })
    );
  });

  it('keeps Not applicable while it is the active filter', () => {
    renderBar({ statusFilter: 'not_applicable' });
    expect(screen.getByText('Not applicable')).toBeInTheDocument();
  });

  it('hides Inconclusive and Not applicable when the run has none', () => {
    renderBar();
    expect(screen.queryByText('Not applicable')).not.toBeInTheDocument();
    expect(screen.getByText('Failed')).toBeInTheDocument();
    expect(screen.queryByText('Inconclusive')).not.toBeInTheDocument();
  });

  it('offers Inconclusive when the run has some', () => {
    const onFilterChange = renderBar({ hasInconclusive: true });
    fireEvent.click(screen.getByText('Inconclusive'));
    expect(onFilterChange).toHaveBeenCalledWith(
      expect.objectContaining({ statusFilter: 'inconclusive' })
    );
  });

  it('keeps Inconclusive while it is the active filter', () => {
    renderBar({ statusFilter: 'inconclusive', hasInconclusive: false });
    expect(screen.getByText('Inconclusive')).toBeInTheDocument();
  });
});
