import React from 'react';
import { render, screen } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';

import { ConnectionForm } from '../ConnectionForm';
import { Model } from '@/utils/api-client/interfaces/model';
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

  it('requires a test before saving a new key on an existing model', async () => {
    const user = userEvent.setup();
    const onCanSaveChange = jest.fn();
    render(
      <ConnectionForm
        open
        mode="edit"
        model={
          {
            id: 'm1',
            name: 'my-vllm',
            model_name: 'my-model',
            provider_type: { type_value: 'vllm' },
          } as unknown as Model
        }
        provider={null}
        onClose={jest.fn()}
        onCanSaveChange={onCanSaveChange}
      />
    );

    expect(onCanSaveChange).toHaveBeenLastCalledWith(true);

    await user.type(screen.getByLabelText(/API Key \(optional\)/), 'new-key');

    expect(onCanSaveChange).toHaveBeenLastCalledWith(false);
  });
});
