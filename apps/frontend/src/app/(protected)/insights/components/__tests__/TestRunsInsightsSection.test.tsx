import { insightsTestRunKeys } from '@/constants/query-keys';
import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expectControls, filters, mockQuery } from '../chart-test-utils';
import TestRunsInsightsSection from '../TestRunsInsightsSection';

it('renders both run charts from one query even without durations', async () => {
  const user = userEvent.setup();
  mockQuery.mockResolvedValue({
    testRuns: {
      rows: [
        {
          test_set: 'Safety',
          completion_rate: 60,
          avg_duration_ms: null,
          p95_duration_ms: null,
        },
      ],
    },
  });
  render(<TestRunsInsightsSection filters={filters} />);
  await screen.findByText('Completion rate by test set');
  expect(screen.getByText('Run duration by test set')).toBeInTheDocument();
  expect(mockQuery).toHaveBeenCalledTimes(1);
  expect(mockQuery).toHaveBeenCalledWith({
    testRuns: expect.objectContaining({
      entity: 'test_run',
      group_by: ['test_set'],
      measures: ['completion_rate', 'avg_duration_ms', 'p95_duration_ms'],
    }),
  });
  expectControls(2);
  await user.click(screen.getAllByRole('button', { name: 'Show data' })[1]);
  expect(screen.getByRole('table')).not.toHaveTextContent(/NaN|null|undefined/);
});

it('separates run selection changes but reuses runs for trace-only filters', () => {
  const key = insightsTestRunKeys.scope;
  expect(key({ ...filters, includeExperiments: true })).not.toEqual(
    key(filters)
  );
  expect(key({ ...filters, runTags: ['nightly'] })).not.toEqual(key(filters));
  const traces = { ...filters, environments: ['prod'] };
  expect(key(traces)).toEqual(key(filters));
});
