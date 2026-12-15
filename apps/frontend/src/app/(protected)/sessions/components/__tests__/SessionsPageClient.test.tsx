import React from 'react';
import { render, screen } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import { THEME_MODES, themeWrapper } from '@/test/theme-modes';
import type { DevSession } from '@/utils/api-client/interfaces/dev-session';
import SessionsPageClient from '../SessionsPageClient';

const mockList = jest.fn();
let mockCanRead = true;

jest.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
  usePathname: () => '/sessions',
}));
jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: {}, status: 'authenticated' }),
}));
jest.mock('@/components/common/Can', () => ({
  useCan: () => mockCanRead,
  useCanWithStatus: () => ({ allowed: mockCanRead, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getDevSessionsClient: () => ({ list: mockList }),
  })),
}));

const SESSIONS: DevSession[] = [
  {
    id: 's1',
    title: 'Fix double refunds',
    status: 'active',
    approval_mode: 'plan',
    budget_usd: 2,
    created_at: '2026-12-07T10:00:00Z',
    permitted_actions: ['dev_session:read'],
  },
  {
    id: 's2',
    title: 'Test the order lookup',
    status: 'kept',
    approval_mode: 'plan',
    budget_usd: null,
    created_at: '2026-12-06T10:00:00Z',
    permitted_actions: ['dev_session:read'],
  },
];

function renderPage(theme = THEME_MODES[0][1]) {
  return render(<SessionsPageClient />, { wrapper: themeWrapper(theme) });
}

beforeEach(() => {
  mockCanRead = true;
  mockList.mockReset();
});

describe('SessionsPageClient', () => {
  it('lists each session with its link, status and budget', async () => {
    mockList.mockResolvedValue(SESSIONS);
    renderPage();
    expect(
      await screen.findByRole('link', { name: 'Fix double refunds' })
    ).toHaveAttribute('href', '/sessions/s1');
    expect(screen.getByText('In progress')).toBeInTheDocument();
    expect(screen.getByText('$2.00')).toBeInTheDocument();
    expect(screen.getByText('Not set')).toBeInTheDocument();
  });

  it('says how sessions start when there are none', async () => {
    mockList.mockResolvedValue([]);
    renderPage();
    expect(await screen.findByText('No sessions yet')).toBeInTheDocument();
  });

  it('says when the list could not load', async () => {
    mockList.mockRejectedValue(new Error('boom'));
    renderPage();
    expect(
      await screen.findByText('Could not load the sessions.')
    ).toBeInTheDocument();
  });

  it('denies access without read permission', () => {
    mockCanRead = false;
    renderPage();
    expect(mockList).not.toHaveBeenCalled();
    expect(
      screen.queryByRole('table', { name: 'Sessions' })
    ).not.toBeInTheDocument();
  });
});

describe.each(THEME_MODES)('accessibility in %s mode', (_mode, theme) => {
  it('the list has no violations', async () => {
    mockList.mockResolvedValue(SESSIONS);
    const { container } = renderPage(theme);
    await screen.findByRole('table', { name: 'Sessions' });
    expect(await axe(container)).toHaveNoViolations();
  });

  it('the empty state has no violations', async () => {
    mockList.mockResolvedValue([]);
    const { container } = renderPage(theme);
    await screen.findByText('No sessions yet');
    expect(await axe(container)).toHaveNoViolations();
  });
});
