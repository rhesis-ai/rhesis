import React from 'react';
import { render, screen } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import { THEME_MODES, themeWrapper } from '@/test/theme-modes';
import type { DevSessionPage } from '@/utils/api-client/interfaces/dev-session';
import SessionDetailClient from '../SessionDetailClient';
import {
  APPROVED_SESSION,
  AWAITING_APPROVAL_NO_BUTTON,
  AWAITING_APPROVAL_SESSION,
  BUSY_SESSION,
  DISCARDED_SESSION,
  EMPTY_SESSION,
  OVER_BUDGET_SESSION,
  UNJUDGED_SESSION,
} from '../__fixtures__/session-fixtures';

let mockParams = new URLSearchParams();
const mockSetStatus = jest.fn();
const mockApprove = jest.fn();
const mockSetApprovalMode = jest.fn();
const mockShow = jest.fn();

jest.mock('next/navigation', () => ({
  useSearchParams: () => mockParams,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
  usePathname: () => '/sessions/x',
}));
jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: null, status: 'unauthenticated' }),
}));
jest.mock('@/components/common/Can', () => {
  const actual = jest.requireActual('@/utils/affordances');
  return {
    useCan: () => true,
    useCanWithStatus: () => ({ allowed: true, loading: false }),
    Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
    can: actual.can,
  };
});
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: mockShow }),
}));
jest.mock('@/app/(protected)/traces/components/TraceDrawer', () => ({
  __esModule: true,
  default: ({ open, traceId }: { open: boolean; traceId: string | null }) =>
    open ? (
      <div role="dialog" aria-label="Trace">
        {traceId}
      </div>
    ) : null,
}));
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getDevSessionsClient: () => ({
      setStatus: mockSetStatus,
      approve: mockApprove,
      setApprovalMode: mockSetApprovalMode,
    }),
  })),
}));

function renderPage(page: DevSessionPage, theme = THEME_MODES[0][1]) {
  return render(
    <SessionDetailClient sessionId={page.id} initialPage={page} />,
    {
      wrapper: themeWrapper(theme),
    }
  );
}

const tab = (name: RegExp) => screen.getByRole('tab', { name });

beforeEach(() => {
  mockParams = new URLSearchParams();
  mockSetStatus.mockReset();
  mockApprove.mockReset();
  mockSetApprovalMode.mockReset();
  mockShow.mockReset();
});

describe('SessionDetailClient', () => {
  it('shows counts in parentheses on the tabs', () => {
    renderPage(BUSY_SESSION);
    expect(tab(/^Runs \(2\)$/)).toBeInTheDocument();
    expect(tab(/^What went wrong \(1\)$/)).toBeInTheDocument();
    expect(tab(/^Did it help \(4\)$/)).toBeInTheDocument();
    expect(tab(/^What it made \(10\)$/)).toBeInTheDocument();
  });

  it('says when nothing has happened yet', () => {
    renderPage(EMPTY_SESSION);
    expect(screen.getByText('No plan yet')).toBeInTheDocument();
  });

  it('opens on the runs tab for a run link, with the run in progress', () => {
    mockParams = new URLSearchParams({ run: BUSY_SESSION.runs[1].run.id });
    renderPage(BUSY_SESSION);
    expect(tab(/^Runs/)).toHaveAttribute('aria-selected', 'true');
    expect(
      screen.getByText('Running, 5 of 16 conversations done')
    ).toBeInTheDocument();
  });

  it('opens the failing step of a failure group', async () => {
    renderPage(BUSY_SESSION);
    await userEvent.click(tab(/^What went wrong/));
    expect(
      screen.getByText('orders/G7.refunds: (none) -> 2')
    ).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole('button', { name: 'Show the failing step' })
    );
    expect(screen.getByRole('dialog', { name: 'Trace' })).toHaveTextContent(
      'a'.repeat(32)
    );
  });

  it('says each verdict and its noise band in words', () => {
    mockParams = new URLSearchParams({ comparison: 'c-better' });
    renderPage(BUSY_SESSION);
    expect(
      screen.getAllByRole('img', {
        name: /14% to 100%\. Unchanged code moves by up to 57 points; this moved 86 points, so it is better\./,
      })
    ).toHaveLength(1);
    expect(
      screen.getByRole('img', { name: /can't be told apart from noise/ })
    ).toBeInTheDocument();
    expect(screen.getAllByText('Too few conversations').length).toBeGreaterThan(
      0
    );
    expect(
      screen.getAllByText(
        /A conversation took 0.38 s before and 0.52 s after\. Time moves with how busy the machine is, so it gets no verdict\./
      ).length
    ).toBeGreaterThan(0);
  });

  it('asks before discarding and keeps in one click', async () => {
    mockSetStatus.mockResolvedValue({});
    renderPage(BUSY_SESSION);
    await userEvent.click(screen.getByRole('button', { name: 'Keep' }));
    expect(mockSetStatus).toHaveBeenCalledWith(BUSY_SESSION.id, 'kept');
    await userEvent.click(screen.getByRole('button', { name: 'Discard' }));
    expect(screen.getByText('Discard this session?')).toBeInTheDocument();
  });

  it('hides keep and discard without the update affordance', () => {
    renderPage({ ...BUSY_SESSION, permitted_actions: ['dev_session:read'] });
    expect(screen.queryByRole('button', { name: 'Keep' })).toBeNull();
  });

  it('never says every check passed when conversations were not judged', async () => {
    renderPage(UNJUDGED_SESSION);
    await userEvent.click(tab(/^What went wrong/));
    expect(screen.queryByText('Nothing failed')).toBeNull();
    expect(
      screen.getByText('3 conversations were not judged')
    ).toBeInTheDocument();
    expect(
      screen.getByText('No changes named `refunds` were recorded.')
    ).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: 'See all 3 on run 1' })
    ).toHaveAttribute('href', `/test-runs/${UNJUDGED_SESSION.runs[0].run.id}`);
    await userEvent.click(
      screen.getByRole('button', { name: 'Show the conversation' })
    );
    expect(screen.getByRole('dialog', { name: 'Trace' })).toHaveTextContent(
      'e'.repeat(32)
    );
  });

  it('says why nothing was spent after a run', () => {
    renderPage(UNJUDGED_SESSION);
    expect(
      screen.getByText('$0.00 of $2.00, no priced model calls')
    ).toBeInTheDocument();
  });

  it('says why it stopped over budget, and that a discard can be undone', () => {
    renderPage(OVER_BUDGET_SESSION);
    expect(screen.getByText(/needed \$0.60/)).toBeInTheDocument();
    renderPage(DISCARDED_SESSION);
    expect(screen.getByText(/This session was discarded/)).toBeInTheDocument();
  });

  it('approves the budget and plan it showed, with one click', async () => {
    mockApprove.mockResolvedValue({});
    renderPage(AWAITING_APPROVAL_SESSION);
    await userEvent.click(
      screen.getByRole('button', { name: 'Approve plan and $2.00' })
    );
    expect(mockApprove).toHaveBeenCalledWith(AWAITING_APPROVAL_SESSION.id, {
      budget_usd: 2,
      plan_fingerprint: 'f1',
    });
  });

  it('says why when the plan changed before the click', async () => {
    mockApprove.mockRejectedValue(
      new Error(
        'API error: 409 - The plan or budget changed since this page loaded.'
      )
    );
    renderPage(AWAITING_APPROVAL_SESSION);
    await userEvent.click(
      screen.getByRole('button', { name: 'Approve plan and $2.00' })
    );
    expect(mockShow).toHaveBeenCalledWith(
      'The plan or budget changed since this page loaded.',
      { severity: 'error' }
    );
  });

  it('brings the approval into view from the agent link, without focusing the button', () => {
    mockParams = new URLSearchParams('approve=1');
    renderPage(AWAITING_APPROVAL_SESSION);
    expect(
      screen.getByRole('button', { name: 'Approve plan and $2.00' })
    ).not.toHaveFocus();
    expect(screen.getByRole('alert')).toHaveFocus();
  });

  it('lets the developer choose to approve each run', async () => {
    mockSetApprovalMode.mockResolvedValue({});
    renderPage(AWAITING_APPROVAL_SESSION);
    await userEvent.click(
      screen.getByRole('combobox', { name: 'The coding agent asks you' })
    );
    await userEvent.click(
      screen.getByRole('option', { name: 'Before each run' })
    );
    expect(mockSetApprovalMode).toHaveBeenCalledWith(
      AWAITING_APPROVAL_SESSION.id,
      'each_run'
    );
  });

  it('offers no button when the server says this viewer cannot approve', () => {
    renderPage(AWAITING_APPROVAL_NO_BUTTON);
    expect(
      screen.queryByRole('button', { name: /Approve plan/ })
    ).not.toBeInTheDocument();
    expect(
      screen.getByText(/Only the person who started the session/)
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('combobox', { name: 'The coding agent asks you' })
    ).not.toBeInTheDocument();
  });

  it('says when the plan was approved', () => {
    renderPage(APPROVED_SESSION);
    expect(
      screen.getByText(/You approved the plan and a budget of \$2.00/)
    ).toBeInTheDocument();
  });
});

describe.each(THEME_MODES)('accessibility in %s mode', (_mode, theme) => {
  const states: [string, DevSessionPage, RegExp][] = [
    ['an empty session', EMPTY_SESSION, /^Plan$/],
    ['runs, one in progress', BUSY_SESSION, /^Runs/],
    ['a failed run', BUSY_SESSION, /^What went wrong/],
    ['comparisons of every verdict', BUSY_SESSION, /^Did it help/],
    ['code changes', BUSY_SESSION, /^Code changes/],
    ['what it made', BUSY_SESSION, /^What it made/],
    ['over budget', OVER_BUDGET_SESSION, /^Plan$/],
    ['awaiting approval', AWAITING_APPROVAL_SESSION, /^Plan$/],
    ['awaiting approval, no button', AWAITING_APPROVAL_NO_BUTTON, /^Plan$/],
    ['approved', APPROVED_SESSION, /^Plan$/],
    ['discarded', DISCARDED_SESSION, /^What it made/],
    ['conversations not judged', UNJUDGED_SESSION, /^What went wrong/],
  ];
  it.each(states)('%s has no violations', async (_name, page, tabName) => {
    const { container } = renderPage(page, theme);
    await userEvent.click(tab(tabName));
    expect(await axe(container)).toHaveNoViolations();
  });

  it('the approval mode menu has no violations', async () => {
    renderPage(AWAITING_APPROVAL_SESSION, theme);
    await userEvent.click(
      screen.getByRole('combobox', { name: 'The coding agent asks you' })
    );
    expect(await axe(screen.getByRole('listbox'))).toHaveNoViolations();
  });
});
