import { screen } from '@testing-library/react';
import { DEFAULT_INSIGHTS_FILTERS } from '../types';

export const mockQuery = jest.fn();
export const mockRunIds = jest.fn(async (..._args: unknown[]) => ['run']);
export const filters = {
  ...DEFAULT_INSIGHTS_FILTERS,
  endpointId: 'ep',
  testSetIds: ['set'],
  timeRange: '1m' as const,
};

jest.mock('@/hooks/useIsAuthenticated', () => ({
  useIsAuthenticated: () => true,
}));
jest.mock('@/hooks/useInsightsFailedTestIds', () => ({
  fetchInsightsQueryTestRunIds: (...args: unknown[]) => mockRunIds(...args),
}));
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getInsightsClient: () => ({ getInsightsQuery: mockQuery }),
  })),
}));
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));
// Only stub the plot primitives that require DOM layout in jsdom.
export const mockBarChart = jest.fn((_props: unknown) => null);
jest.mock('@mui/x-charts/BarChart', () => ({
  BarChart: (props: unknown) => mockBarChart(props),
}));
jest.mock('@mui/x-charts/LineChart', () => ({ LineChart: () => null }));
jest.mock('@mui/x-charts/ScatterChart', () => ({ ScatterChart: () => null }));
jest.mock('@mui/x-charts/RadarChart', () => ({ RadarChart: () => null }));
jest.mock('@mui/x-charts/ChartsReferenceLine', () => ({
  ChartsReferenceLine: () => null,
}));

export function expectControls(count: number) {
  for (const name of ['Show data', 'Export']) {
    expect(screen.getAllByRole('button', { name })).toHaveLength(count);
  }
}
