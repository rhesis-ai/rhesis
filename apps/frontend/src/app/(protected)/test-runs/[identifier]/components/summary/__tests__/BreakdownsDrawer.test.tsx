import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import BreakdownsDrawer from '../BreakdownsDrawer';

const mockGetInsightsQuery = jest.fn();

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getInsightsClient: () => ({ getInsightsQuery: mockGetInsightsQuery }),
  })),
}));

describe('BreakdownsDrawer', () => {
  it('lists the worst category first and one with nothing to rate last', async () => {
    mockGetInsightsQuery.mockResolvedValue({
      categories: {
        rows: [
          { category: 'Cancelled', passed: 0, failed: 0, pass_rate: null },
          { category: 'Half', passed: 1, failed: 1, pass_rate: 50 },
          { category: 'Failing', passed: 0, failed: 2, pass_rate: 0 },
        ],
      },
      topics: { rows: [] },
    });
    render(<BreakdownsDrawer testRunId="run-1" />);
    await userEvent.setup().click(screen.getByText('Breakdowns'));

    await screen.findByText('Cancelled');
    expect(
      ['Failing', 'Half', 'Cancelled'].map(
        name => screen.getByText(name).parentElement?.textContent
      )
    ).toEqual([
      'Failing2 tests0.0%Needs Review',
      'Half2 tests50.0%Needs Review',
      'Cancelled0 testsNo data',
    ]);
    expect(
      screen.getAllByText(/^(Failing|Half|Cancelled)$/).map(e => e.textContent)
    ).toEqual(['Failing', 'Half', 'Cancelled']);
  });
});
