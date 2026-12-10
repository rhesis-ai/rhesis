import React from 'react';
import { render, screen } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';

import { ConnectionForm } from '../ConnectionForm';
import { TypeLookup } from '@/utils/api-client/interfaces/type-lookup';

const mockTestConnection = jest.fn();

// Stable reference, as in next-auth: the form's effects depend on `session`.
const mockSession = { data: { user: {} }, status: 'authenticated' };

jest.mock('next-auth/react', () => ({
  useSession: () => mockSession,
}));

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn(() => ({
    getModelsClient: () => ({ testConnection: mockTestConnection }),
  })),
}));

describe('ConnectionForm with a vLLM provider', () => {
  beforeEach(() => {
    mockTestConnection.mockResolvedValue({ success: true, message: 'ok' });
  });

  it('tests the connection to a keyless server', async () => {
    const user = userEvent.setup();
    render(
      <ConnectionForm
        open
        provider={{ id: 'p1', type_value: 'vllm' } as unknown as TypeLookup}
        onClose={jest.fn()}
      />
    );

    expect(screen.getByLabelText(/API Key \(optional\)/)).not.toBeRequired();

    await user.type(
      screen.getByRole('combobox', { name: /model name/i }),
      'my-model'
    );
    await user.click(screen.getByRole('button', { name: /^test$/i }));

    expect(mockTestConnection).toHaveBeenCalledWith(
      expect.objectContaining({ provider: 'vllm', api_key: '' })
    );
  });
});
