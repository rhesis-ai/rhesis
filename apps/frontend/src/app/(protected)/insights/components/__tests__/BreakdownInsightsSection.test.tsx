import React, { useState } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { axe } from 'jest-axe';
import {
  expectControls,
  filters,
  mockBarChart,
  mockQuery,
  mockRunIds,
} from '../chart-test-utils';
import BreakdownInsightsSection from '../BreakdownInsightsSection';
import type { InsightsBreakdown } from '../../types';
import type { InsightsQueryRequest } from '@/utils/api-client/interfaces/insights';
import lightTheme from '@/styles/theme';

function Breakdown() {
  const [dimension, setDimension] = useState<InsightsBreakdown>('requirement');
  return (
    <BreakdownInsightsSection
      filters={filters}
      breakdown={dimension}
      onBreakdownChange={setDimension}
      endpointName="Assistant"
      searchQuery="ASSIST"
    >
      Requirement view
    </BreakdownInsightsSection>
  );
}

it('switches dimensions, filters rows and focuses the selected endpoint', async () => {
  const user = userEvent.setup();
  mockQuery.mockImplementation(async ({ breakdown }: InsightsQueryRequest) => {
    const dimension = breakdown.group_by?.[0] ?? '';
    return {
      breakdown: {
        rows: [
          { [dimension]: 'Assistant', pass_rate: 73 },
          { [dimension]: 'Other', pass_rate: 35 },
        ],
      },
    };
  });
  const { container } = render(<Breakdown />);
  expect(screen.getByText('Requirement view')).toBeInTheDocument();
  expect(mockQuery).not.toHaveBeenCalled();
  for (const name of ['Topic', 'Category', 'Test set', 'Endpoint']) {
    await user.click(screen.getByRole('button', { name }));
    await screen.findByText(`Pass rate by ${name.toLowerCase()}`);
    expect(mockQuery).toHaveBeenLastCalledWith({
      breakdown: expect.objectContaining({
        group_by: [name.toLowerCase().replace(' ', '_')],
      }),
    });
    // Only the endpoint comparison looks up the runs of every endpoint.
    expect(mockRunIds).toHaveBeenLastCalledWith(
      expect.anything(),
      expect.objectContaining({
        endpointId: name === 'Endpoint' ? '' : 'ep',
        testSetIds: ['set'],
        timeRange: '1m',
      })
    );
    expectControls(1);
  }
  expect(mockBarChart).toHaveBeenLastCalledWith(
    expect.objectContaining({
      yAxis: [
        expect.objectContaining({
          data: ['Assistant'],
          colorMap: expect.objectContaining({
            colors: [lightTheme.chartPalettes.architect.series[0]],
          }),
        }),
      ],
    })
  );
  expect(await axe(container)).toHaveNoViolations();
});
