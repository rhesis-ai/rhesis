import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import ResetPasswordPage from '../page';

jest.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams('token=valid-token'),
}));

jest.mock('@/utils/url-resolver', () => ({
  getBaseUrl: () => 'https://app.example.com/api/backend',
}));

jest.mock('@/components/auth/AuthPageShell', () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
}));

describe('ResetPasswordPage', () => {
  beforeEach(() => {
    jest.resetAllMocks();
  });

  it('shows a fallback error message when the error response is not valid JSON', async () => {
    const user = userEvent.setup();
    (global.fetch as jest.Mock) = jest
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: () => Promise.resolve({ password_policy: null }),
      } as unknown as Response)
      .mockResolvedValueOnce({
        ok: false,
        status: 502,
        json: () =>
          Promise.reject(new SyntaxError('Unexpected token < in JSON')),
      } as unknown as Response);

    render(<ResetPasswordPage />);

    await user.type(
      screen.getByLabelText(/^new password/i, { selector: 'input' }),
      'StrongPass!2026#XyZ'
    );
    await user.type(
      screen.getByLabelText(/^confirm password/i, { selector: 'input' }),
      'StrongPass!2026#XyZ'
    );
    await user.click(screen.getByRole('button', { name: /reset password/i }));

    expect(
      await screen.findByText('Failed to reset password')
    ).toBeInTheDocument();
  });
});
