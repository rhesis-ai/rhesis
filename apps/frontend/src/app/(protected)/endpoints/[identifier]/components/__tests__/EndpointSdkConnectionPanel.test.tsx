import React from 'react';
import { render, screen } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import type { Endpoint } from '@/utils/api-client/interfaces/endpoint';
import EndpointSdkConnectionPanel from '../EndpointSdkConnectionPanel';

let mockEndpoint: Endpoint;
jest.mock('../EndpointDetailContext', () => ({
  useEndpointDetailContext: () => ({ endpoint: mockEndpoint }),
}));

function sdkEndpoint(overrides: Partial<Endpoint> = {}): Endpoint {
  return {
    id: 'ep-sdk',
    name: 'Travel agent',
    connection_type: 'SDK',
    capabilities: {
      tracing: true,
      trace_context: true,
      connection_type: 'SDK',
      mapped: [],
      multi_turn: false,
    },
    environment: 'development',
    config_source: 'sdk',
    response_format: 'json',
    endpoint_metadata: {
      sdk_connection: { function_name: 'chat', sdk_version: '0.24.0' },
    },
    ...overrides,
  } as Endpoint;
}

describe('EndpointSdkConnectionPanel', () => {
  it('shows the SDK version with no update notice when it is current', async () => {
    mockEndpoint = sdkEndpoint();
    const { container } = render(<EndpointSdkConnectionPanel />);

    expect(screen.getByText('0.24.0')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('asks for the version to update to when the SDK is too old', async () => {
    mockEndpoint = sdkEndpoint({
      endpoint_metadata: {
        sdk_connection: { function_name: 'chat', sdk_version: '0.23.1' },
      },
      sdk_update_to: '0.24.0',
    });
    const { container } = render(<EndpointSdkConnectionPanel />);

    expect(screen.getByText('0.23.1')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Update to rhesis-sdk 0.24.0'
    );
    expect(screen.getByText('pip install -U rhesis-sdk')).toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('says the version was not reported when an old SDK left it out', () => {
    mockEndpoint = sdkEndpoint({
      endpoint_metadata: { sdk_connection: { function_name: 'chat' } },
      sdk_update_to: '0.24.0',
    });
    render(<EndpointSdkConnectionPanel />);

    expect(screen.getByText('Not reported')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Update to rhesis-sdk 0.24.0'
    );
  });
});
