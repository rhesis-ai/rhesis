import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import VerifyEmailPage from '../page';

let mockQuery = new URLSearchParams();
jest.mock('next/navigation', () => ({
  useSearchParams: () => mockQuery,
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

describe('VerifyEmailPage', () => {
  beforeEach(() => {
    jest.resetAllMocks();
    mockQuery = new URLSearchParams({ token: 'verify-token' });
  });

  it('goes back to where the person was heading', async () => {
    const consent = '/oauth/authorize?client_id=cli&state=x%2By';
    mockQuery.set('return_to', consent);
    (global.fetch as jest.Mock) = jest.fn().mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({}),
    } as unknown as Response);

    render(<VerifyEmailPage />);

    expect(
      await screen.findByRole('link', { name: 'Go back to app' })
    ).toHaveAttribute('href', consent);
  });

  it('shows a fallback error message when the error response is not valid JSON', async () => {
    (global.fetch as jest.Mock) = jest.fn().mockResolvedValue({
      ok: false,
      status: 502,
      json: () => Promise.reject(new SyntaxError('Unexpected token < in JSON')),
    } as unknown as Response);

    render(<VerifyEmailPage />);

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Verification failed'
    );
  });

  it('shows an error when a 200 response is not valid JSON', async () => {
    (global.fetch as jest.Mock) = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: () => Promise.reject(new SyntaxError('Unexpected token < in JSON')),
    } as unknown as Response);

    render(<VerifyEmailPage />);

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Unexpected token < in JSON'
    );
  });
});
