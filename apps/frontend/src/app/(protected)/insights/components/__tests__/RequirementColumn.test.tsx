import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import RequirementColumn from '../RequirementColumn';
import { DEFAULT_INSIGHTS_FILTERS } from '../../types';
import { buildRequirementColumns } from '../../utils/requirement-insights-utils';

/** One requirement's card, from the rows the API returns for it. */
function renderColumn(
  overall: { passed: number; failed: number; pass_rate: number | null },
  metrics: Array<{
    metric: string;
    passed: number;
    failed: number;
    pass_rate: number | null;
  }> = []
) {
  const requirement = { requirement_id: 'r-1', requirement: 'Refunds' };
  const [column] = buildRequirementColumns(
    [{ ...requirement, ...overall }],
    [],
    metrics.map(metric => ({ ...requirement, ...metric }))
  );
  return render(
    <RequirementColumn
      column={column}
      insightsFilters={DEFAULT_INSIGHTS_FILTERS}
      expanded
    />
  );
}

describe('RequirementColumn', () => {
  it('shows no rate when nothing was judged', () => {
    renderColumn({ passed: 0, failed: 0, pass_rate: null });

    expect(screen.getByText('No tests')).toBeInTheDocument();
    expect(screen.queryByText(/%/)).not.toBeInTheDocument();
  });

  it('shows 0% for a metric that always failed and a dash for one that errored', () => {
    renderColumn({ passed: 1, failed: 1, pass_rate: 50 }, [
      { metric: 'All errored', passed: 0, failed: 0, pass_rate: null },
      { metric: 'All failed', passed: 0, failed: 2, pass_rate: 0 },
    ]);

    // The metric to look at first comes first; the one with no verdict is last.
    expect(
      screen.getAllByText(/^All /).map(name => name.parentElement?.textContent)
    ).toEqual(['All failed0%', 'All errored—']);
  });
});
