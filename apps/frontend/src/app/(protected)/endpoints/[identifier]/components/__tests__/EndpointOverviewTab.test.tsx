import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import type { Endpoint } from '@/utils/api-client/interfaces/endpoint';
import EndpointOverviewTab from '../EndpointOverviewTab';

jest.mock('@/components/common/Can', () => ({
  useCan: () => true,
  useCanWithStatus: () => ({ allowed: true, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));

jest.mock('../EndpointReportPanel', () => ({
  __esModule: true,
  default: () => null,
}));

jest.mock('@/contexts/FeaturesContext', () => ({
  useMaxEndpointTimeoutSeconds: () => 600,
}));

const mockSaveFields = jest.fn();
const sdkEndpoint = {
  id: 'ep-1',
  name: 'Slow agent',
  connection_type: 'SDK',
  environment: 'development',
  config_source: 'manual',
  response_format: 'json',
  timeout_seconds: 120,
} as Endpoint;
let mockEndpoint = sdkEndpoint;

jest.mock('../EndpointDetailContext', () => ({
  useEndpointDetailContext: () => ({
    endpoint: mockEndpoint,
    projects: {},
    saveFields: mockSaveFields,
  }),
}));

function editTimeout(value: string) {
  render(<EndpointOverviewTab />);
  fireEvent.click(screen.getAllByRole('button', { name: /edit/i })[0]);
  fireEvent.change(screen.getByLabelText('Timeout (seconds)'), {
    target: { value },
  });
}

describe('EndpointOverviewTab timeout', () => {
  beforeEach(() => {
    mockSaveFields.mockReset();
    mockEndpoint = sdkEndpoint;
  });

  it('shows the server ceiling and does not save a value above it', async () => {
    editTimeout('601');

    expect(
      screen.getByText('Enter whole seconds from 1 to 600.')
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() => expect(mockSaveFields).not.toHaveBeenCalled());
  });

  it('saves a value within the ceiling', async () => {
    editTimeout('600');
    fireEvent.click(screen.getByRole('button', { name: /save/i }));

    await waitFor(() =>
      expect(mockSaveFields).toHaveBeenCalledWith(
        expect.objectContaining({ timeout_seconds: 600 })
      )
    );
  });

  it('saves an empty value as the system default', async () => {
    editTimeout('');
    fireEvent.click(screen.getByRole('button', { name: /save/i }));

    await waitFor(() =>
      expect(mockSaveFields).toHaveBeenCalledWith(
        expect.objectContaining({ timeout_seconds: null })
      )
    );
  });
});

describe('EndpointOverviewTab trace context', () => {
  beforeEach(() => {
    mockSaveFields.mockReset();
    mockEndpoint = {
      ...sdkEndpoint,
      connection_type: 'REST',
      endpoint_metadata: {
        propagate_trace_context: false,
        timeout_seconds: 120,
      },
    } as Endpoint;
  });

  it('shows whether a REST endpoint sends trace context', async () => {
    const { container } = render(<EndpointOverviewTab />);

    expect(screen.getByText('Trace context')).toBeInTheDocument();
    expect(screen.getByText('Not sent')).toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('turns it on without resending the timeout', async () => {
    const { container } = render(<EndpointOverviewTab />);
    fireEvent.click(screen.getAllByRole('button', { name: /edit/i })[0]);
    expect(await axe(container)).toHaveNoViolations();

    fireEvent.click(screen.getByLabelText('Send trace context'));
    fireEvent.click(screen.getByRole('button', { name: /save/i }));

    await waitFor(() =>
      expect(mockSaveFields).toHaveBeenCalledWith(
        expect.objectContaining({
          endpoint_metadata: { propagate_trace_context: true },
        })
      )
    );
  });

  it('offers the switch on a WebSocket endpoint too', () => {
    mockEndpoint = { ...sdkEndpoint, connection_type: 'WebSocket' } as Endpoint;
    render(<EndpointOverviewTab />);

    expect(screen.getByText('Sent')).toBeInTheDocument();
  });

  it('says not sent while tracing is off', () => {
    mockEndpoint = {
      ...sdkEndpoint,
      connection_type: 'REST',
      disable_tracing: true,
    } as Endpoint;
    render(<EndpointOverviewTab />);

    expect(screen.getByText('Not sent')).toBeInTheDocument();
  });

  it('has no toggle for an SDK endpoint', () => {
    mockEndpoint = sdkEndpoint;
    render(<EndpointOverviewTab />);

    expect(screen.queryByText('Trace context')).not.toBeInTheDocument();
  });
});
