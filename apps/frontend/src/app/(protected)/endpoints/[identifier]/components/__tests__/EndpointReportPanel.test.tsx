import React from 'react';
import { render as baseRender, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { axe } from 'jest-axe';
import type { EndpointReport } from '@/utils/api-client/interfaces/endpoint';
import EndpointReportPanel from '../EndpointReportPanel';

const mockGetReport = jest.fn();

jest.mock('@/hooks/useIsAuthenticated', () => ({
  useIsAuthenticated: () => true,
}));

function render(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return baseRender(
    <QueryClientProvider client={client}>{ui}</QueryClientProvider>
  );
}

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getEndpointsClient: () => ({ getEndpointReport: mockGetReport }),
    getMetricsClient: () => ({
      getMetricTargetOptions: () =>
        Promise.resolve({
          targets: [
            { on: 'tool_call', label: 'Each tool call' },
            { on: 'retrieval', label: 'Each retrieval' },
          ],
        }),
    }),
  })),
}));

jest.mock('../EndpointDetailContext', () => ({
  useEndpointDetailContext: () => ({ endpoint: { id: 'ep-1' } }),
}));

const base: EndpointReport = {
  endpoint_id: 'ep-1',
  since: '2026-11-23T00:00:00Z',
  traces: 0,
  partial: false,
  tier: 'none',
  kinds: [],
  fields: { duration: false, status: false, tokens: false, cost: false },
  reported_keys: [],
  targets: [
    { on: 'turn', availability: 'seen', traces: 0 },
    {
      on: 'retrieval',
      availability: 'not_possible',
      traces: 0,
      hint: 'Map context in the response mapping, or turn on trace context.',
    },
  ],
};

const traced: EndpointReport = {
  ...base,
  traces: 42,
  tier: 'traced',
  kinds: [
    {
      kind: 'tool.invoke',
      target: 'tool_call',
      spans: 96,
      traces: 30,
      reported_share: 0,
      timed_share: 1,
      names: [
        { name: 'lookup_order', count: 30 },
        { name: 'issue_refund', count: 12 },
      ],
    },
  ],
  fields: { duration: true, status: true, tokens: true, cost: false },
  reported_keys: ['rhesis.reported.metadata.channel'],
};

describe('EndpointReportPanel', () => {
  beforeEach(() => mockGetReport.mockReset());

  it('reads the last 7 days of the endpoint', async () => {
    mockGetReport.mockResolvedValue(base);
    render(<EndpointReportPanel />);
    await screen.findByText(/No call to this endpoint left a trace/);
    expect(mockGetReport).toHaveBeenCalledWith('ep-1', 7);
  });

  it('shows the empty state with how to get more', async () => {
    mockGetReport.mockResolvedValue(base);
    const { container } = render(<EndpointReportPanel />);

    expect(
      await screen.findByText(/No call to this endpoint left a trace/)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Traces your app sends without going through Rhesis/)
    ).toBeInTheDocument();
    expect(await screen.findByText('Each retrieval')).toBeInTheDocument();
    expect(
      screen.getByText(/Map context in the response mapping/)
    ).toBeVisible();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('shows the tier, kinds, fields and reported keys', async () => {
    mockGetReport.mockResolvedValue(traced);
    const { container } = render(<EndpointReportPanel />);

    expect(await screen.findByText('Traced')).toBeInTheDocument();
    const table = screen.getByRole('table', {
      name: 'Span kinds in recent traces',
    });
    expect(table).toHaveTextContent('tool.invoke');
    expect(table).toHaveTextContent('issue_refund (12)');
    expect(table).toHaveTextContent('Each tool call');
    expect(screen.getByText('Timing, Status, Tokens')).toBeInTheDocument();
    expect(
      screen.getByText('rhesis.reported.metadata.channel')
    ).toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('says when the report is partial', async () => {
    mockGetReport.mockResolvedValue({ ...traced, partial: true });
    render(<EndpointReportPanel />);
    expect(
      await screen.findByText(/shows only part of them/)
    ).toBeInTheDocument();
  });

  it('does not call a report cut short before any trace "no traces"', async () => {
    mockGetReport.mockResolvedValue({
      ...base,
      partial: true,
      tier: 'unknown',
    });
    const { container } = render(<EndpointReportPanel />);

    expect(
      await screen.findByText(/shows only part of them/)
    ).toBeInTheDocument();
    expect(
      screen.queryByText(/No call to this endpoint left a trace/)
    ).not.toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('shows an unknown tier when the kinds were not read', async () => {
    mockGetReport.mockResolvedValue({
      ...base,
      traces: 3,
      partial: true,
      tier: 'unknown',
    });
    render(<EndpointReportPanel />);
    expect(await screen.findByText('Unknown')).toBeInTheDocument();
  });

  it('says when the report could not be read', async () => {
    mockGetReport.mockRejectedValue(new Error('boom'));
    render(<EndpointReportPanel />);
    expect(
      await screen.findByText(/Could not read what this endpoint reports/)
    ).toBeInTheDocument();
  });
});
