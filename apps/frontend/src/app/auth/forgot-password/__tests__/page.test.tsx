import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import ForgotPasswordPage from '../page';

jest.mock('@/utils/url-resolver', () => ({
  getBaseUrl: () => 'https://app.example.com/api/backend',
}));

jest.mock('@/components/auth/AuthPageShell', () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
}));

describe('ForgotPasswordPage', () => {
  beforeEach(() => {
    jest.resetAllMocks();
  });

  it('shows a fallback error message when the error response is not valid JSON', async () => {
    const user = userEvent.setup();
    (global.fetch as jest.Mock) = jest.fn().mockResolvedValue({
      ok: false,
      status: 502,
      json: () => Promise.reject(new SyntaxError('Unexpected token < in JSON')),
    } as unknown as Response);

    render(<ForgotPasswordPage />);

    await user.type(screen.getByLabelText(/email/i), 'user@example.com');
    await user.click(screen.getByRole('button', { name: /send reset link/i }));

    expect(await screen.findByText('Something went wrong')).toBeInTheDocument();
  });
});
