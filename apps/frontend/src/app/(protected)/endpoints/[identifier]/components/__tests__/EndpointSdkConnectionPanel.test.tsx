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

  it.each([
    ['0.23.1', '0.23.1'],
    [undefined, 'Not reported'],
  ])(
    'asks for the version to update to when the SDK (%s) is too old',
    async (sdkVersion, shown) => {
      mockEndpoint = sdkEndpoint({
        endpoint_metadata: {
          sdk_connection: { function_name: 'chat', sdk_version: sdkVersion },
        },
        sdk_update_to: '0.24.0',
      });
      const { container } = render(<EndpointSdkConnectionPanel />);

      expect(screen.getByText(shown)).toBeInTheDocument();
      expect(screen.getByRole('alert')).toHaveTextContent(
        'Update to rhesis-sdk 0.24.0'
      );
      expect(screen.getByText('pip install -U rhesis-sdk')).toBeInTheDocument();
      expect(await axe(container)).toHaveNoViolations();
    }
  );
});
