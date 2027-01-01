import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import { signIn } from 'next-auth/react';
import MagicLinkPage from '../page';

const CONSENT = '/oauth/authorize?client_id=cli&state=x%2By';

let mockQuery = new URLSearchParams();
jest.mock('next/navigation', () => ({
  useSearchParams: () => mockQuery,
}));

const mockGoToReturnTo = jest.fn();
jest.mock('@/utils/return-to', () => ({
  ...jest.requireActual('@/utils/return-to'),
  goToReturnTo: (value: string | null) => mockGoToReturnTo(value),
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

describe('MagicLinkPage', () => {
  beforeEach(() => {
    jest.resetAllMocks();
    mockQuery = new URLSearchParams({ token: 'magic-token' });
  });

  it.each([
    ['where the person was heading', CONSENT, 'org', CONSENT],
    ['there too for a new account', CONSENT, null, CONSENT],
    ['onboarding for a new account without one', null, null, '/onboarding'],
    ['the default page otherwise', null, 'org', null],
  ])('goes to %s', async (_name, returnTo, organizationId, expected) => {
    if (returnTo) mockQuery.set('return_to', returnTo);
    (signIn as jest.Mock).mockResolvedValue({});
    (global.fetch as jest.Mock) = jest.fn().mockResolvedValue({
      ok: true,
      json: () =>
        Promise.resolve({
          auth_code: 'code',
          user: { organization_id: organizationId },
        }),
    } as unknown as Response);

    render(<MagicLinkPage />);

    await waitFor(() =>
      expect(mockGoToReturnTo).toHaveBeenCalledWith(expected)
    );
  });

  it('keeps the destination when the link has expired', async () => {
    mockQuery.set('return_to', CONSENT);
    (global.fetch as jest.Mock) = jest.fn().mockResolvedValue({
      ok: false,
      json: () => Promise.resolve({ detail: 'Link already used or expired' }),
    } as unknown as Response);

    render(<MagicLinkPage />);

    const back = await screen.findByRole('link', { name: 'Back to sign in' });
    const url = new URL(back.getAttribute('href') ?? '', 'https://app.example');
    expect(url.pathname).toBe('/');
    expect(url.searchParams.get('return_to')).toBe(CONSENT);
  });

  it('shows a fallback error message when the error response is not valid JSON', async () => {
    (global.fetch as jest.Mock) = jest.fn().mockResolvedValue({
      ok: false,
      status: 502,
      json: () => Promise.reject(new SyntaxError('Unexpected token < in JSON')),
    } as unknown as Response);

    render(<MagicLinkPage />);

    expect(
      await screen.findByText('Magic link verification failed')
    ).toBeInTheDocument();
  });

  it('shows an error when a 200 response is not valid JSON', async () => {
    (global.fetch as jest.Mock) = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: () => Promise.reject(new SyntaxError('Unexpected token < in JSON')),
    } as unknown as Response);

    render(<MagicLinkPage />);

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Unexpected token < in JSON'
    );
  });
});
