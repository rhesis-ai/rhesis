import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import ForgotPasswordPage from '../page';

const CONSENT = '/oauth/authorize?client_id=cli&state=x%2By';
jest.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams({ return_to: CONSENT }),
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

describe('ForgotPasswordPage', () => {
  beforeEach(() => {
    jest.resetAllMocks();
  });

  it('sends where the person was heading and keeps it on the way back', async () => {
    const user = userEvent.setup();
    (global.fetch as jest.Mock) = jest
      .fn()
      .mockResolvedValue({ ok: true } as unknown as Response);

    render(<ForgotPasswordPage />);
    await user.type(screen.getByLabelText(/email/i), 'user@example.com');
    await user.click(screen.getByRole('button', { name: /send reset link/i }));

    const back = await screen.findByRole('link', { name: /back to sign in/i });
    const url = new URL(back.getAttribute('href') ?? '', 'https://app.example');
    expect(url.searchParams.get('return_to')).toBe(CONSENT);
    const [, request] = (global.fetch as jest.Mock).mock.calls[0];
    expect(JSON.parse(request.body).return_to).toBe(CONSENT);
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
