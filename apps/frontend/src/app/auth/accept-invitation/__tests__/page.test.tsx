import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import AcceptInvitationPage from '../page';

jest.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams('token=invite-token'),
}));

jest.mock('next-auth/react', () => ({
  signIn: jest.fn(),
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

describe('AcceptInvitationPage', () => {
  beforeEach(() => {
    jest.resetAllMocks();
  });

  it('shows a fallback error message when the error response is not valid JSON', async () => {
    (global.fetch as jest.Mock) = jest.fn().mockResolvedValue({
      ok: false,
      status: 502,
      json: () => Promise.reject(new SyntaxError('Unexpected token < in JSON')),
    } as unknown as Response);

    render(<AcceptInvitationPage />);

    expect(
      await screen.findByText('Could not accept the invitation')
    ).toBeInTheDocument();
  });

  it('shows an error when a 200 response is not valid JSON', async () => {
    (global.fetch as jest.Mock) = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: () => Promise.reject(new SyntaxError('Unexpected token < in JSON')),
    } as unknown as Response);

    render(<AcceptInvitationPage />);

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Unexpected token < in JSON'
    );
  });
});
