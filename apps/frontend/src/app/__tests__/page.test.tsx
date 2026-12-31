import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import LandingPage from '../page';

const mockSignIn = jest.fn();
const mockRouter = { replace: jest.fn() };
let mockQuickStart = true;
let mockSession: { data: unknown; status: string };

jest.mock('next-auth/react', () => ({
  useSession: () => mockSession,
  signIn: (...args: unknown[]) => mockSignIn(...args),
  signOut: jest.fn(),
}));
jest.mock('next/navigation', () => ({ useRouter: () => mockRouter }));
jest.mock('@/contexts/QuickStartContext', () => ({
  useQuickStart: () => mockQuickStart,
}));
jest.mock('@/components/auth/LoginSection', () => ({
  __esModule: true,
  default: () => <div>Sign-in form</div>,
}));
jest.mock('@/components/auth/AuthPageShell', () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

const originalFetch = global.fetch;
const mockFetch = jest.fn();

function visit(query: string) {
  window.history.replaceState({}, '', `/${query}`);
  render(<LandingPage />);
}

beforeEach(() => {
  jest.clearAllMocks();
  mockQuickStart = true;
  mockSession = { data: null, status: 'unauthenticated' };
  mockFetch.mockResolvedValue({
    ok: true,
    json: async () => ({ auth_code: 'code-1' }),
  });
  global.fetch = mockFetch;
});

afterEach(() => {
  global.fetch = originalFetch;
});

describe('Quick Start sign-in', () => {
  it.each([
    ['the home page', '', '/architect'],
    [
      'a page, while signed out',
      '?return_to=%2Ftools%3Ftab%3Done&session_expired=true',
      '/tools?tab=one',
    ],
    [
      'a page, with a session that can no longer be renewed',
      '?return_to=%2Ftools&session_expired=true&force_logout=true',
      '/tools',
    ],
    ['an unsafe page', '?return_to=https%3A%2F%2Fevil.example', '/architect'],
  ])('is automatic when opening %s', async (_, query, callbackUrl) => {
    visit(query);
    await waitFor(() =>
      expect(mockSignIn).toHaveBeenCalledWith('credentials', {
        code: 'code-1',
        redirect: true,
        callbackUrl,
      })
    );
    expect(mockFetch).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['signing out', '?session_expired=true&force_logout=true'],
    ['the session was rejected', '?session_expired=true'],
  ])('waits for the user after %s', async (_, query) => {
    visit(query);
    expect(await screen.findByText('Sign-in form')).toBeInTheDocument();
    expect(mockFetch).not.toHaveBeenCalled();
  });
});

it('shows the sign-in form outside Quick Start', async () => {
  mockQuickStart = false;
  visit('?return_to=%2Ftools&session_expired=true');
  expect(await screen.findByText('Sign-in form')).toBeInTheDocument();
  expect(mockFetch).not.toHaveBeenCalled();
});

describe('Already signed in', () => {
  it.each([
    ['the default page', '', '/architect'],
    ['the page asked for', '?return_to=%2Ftools%3Ftab%3Done', '/tools?tab=one'],
  ])('opens %s', async (_, query, target) => {
    mockQuickStart = false;
    mockSession = { data: { user: { name: 'Ana' } }, status: 'authenticated' };
    visit(query);
    await waitFor(() =>
      expect(mockRouter.replace).toHaveBeenCalledWith(target)
    );
  });
});
