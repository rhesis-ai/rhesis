import MetricDetailPage from '../page';

const getMetric = jest.fn();

jest.mock('../MetricDetailPageTabs', () => ({
  __esModule: true,
  default: () => null,
}));

jest.mock('@/utils/require-session', () => ({
  requireSession: jest.fn().mockResolvedValue({}),
}));

jest.mock('@/utils/server-prefetch', () => ({
  prefetch: jest.fn().mockResolvedValue(undefined),
}));

jest.mock('@/utils/api-client/server-factory', () => ({
  createServerApiFactory: jest.fn().mockResolvedValue({
    getMetricsClient: () => ({ getMetric }),
  }),
}));

describe('MetricDetailPage', () => {
  it('loads the metric with its target warnings', async () => {
    getMetric.mockResolvedValue({ id: 'metric-1', backend_type: null });

    await MetricDetailPage({
      params: Promise.resolve({ identifier: 'metric-1' }),
    });

    expect(getMetric).toHaveBeenCalledWith('metric-1', true);
  });
});
