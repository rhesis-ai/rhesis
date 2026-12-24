import React, { useState } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { axe } from 'jest-axe';
import { expectControls, filters, mockQuery } from '../chart-test-utils';
import PassRateTrendSection from '../PassRateTrendSection';
import {
  DEFAULT_INSIGHTS_TIME_GRAIN,
  type InsightsTimeGrain,
} from '../../types';

function Trend() {
  const [grain, setGrain] = useState<InsightsTimeGrain>(
    DEFAULT_INSIGHTS_TIME_GRAIN
  );
  return (
    <PassRateTrendSection
      filters={filters}
      timeGrain={grain}
      onTimeGrainChange={setGrain}
    />
  );
}

it('starts weekly and requests new buckets on selection', async () => {
  const user = userEvent.setup();
  mockQuery.mockResolvedValue({
    trend: { rows: [{ period: '2026-01-01', pass_rate: 82 }] },
  });
  const { container } = render(<Trend />);
  await screen.findByText('Pass rate by week');
  expect(mockQuery).toHaveBeenCalledWith({
    trend: expect.objectContaining({
      time_grain: 'week',
      months: 1,
      filters: { test_set_ids: ['set'], test_run_ids: ['run'] },
    }),
  });
  expectControls(1);
  await user.click(screen.getByRole('button', { name: 'Monthly' }));
  await screen.findByText('Pass rate by month');
  expect(mockQuery).toHaveBeenLastCalledWith({
    trend: expect.objectContaining({ time_grain: 'month' }),
  });
  expect(await axe(container)).toHaveNoViolations();
});
