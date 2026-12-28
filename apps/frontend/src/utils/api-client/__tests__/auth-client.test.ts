import { changePassword } from '../auth-client';

describe('changePassword', () => {
  beforeEach(() => {
    jest.resetAllMocks();
  });

  it('throws a fallback error when an error response has a non-JSON body', async () => {
    (global.fetch as jest.Mock) = jest.fn().mockResolvedValue({
      ok: false,
      status: 502,
      json: () => Promise.reject(new SyntaxError('Unexpected token < in JSON')),
    } as unknown as Response);

    await expect(
      changePassword({
        current_password: 'old',
        new_password: 'new-password-123',
      })
    ).rejects.toThrow('Password change failed');
  });

  it('throws the backend detail message when an error response is JSON', async () => {
    (global.fetch as jest.Mock) = jest.fn().mockResolvedValue({
      ok: false,
      status: 400,
      json: () => Promise.resolve({ detail: 'Current password is incorrect' }),
    } as unknown as Response);

    await expect(
      changePassword({
        current_password: 'old',
        new_password: 'new-password-123',
      })
    ).rejects.toThrow('Current password is incorrect');
  });
});
