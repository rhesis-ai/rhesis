import React from 'react';
import { render, screen, waitFor } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import { THEME_MODES, themeWrapper } from '@/test/theme-modes';
import type { PlatformKeyStatus } from '@/utils/api-client/interfaces/platform';
import CloudLinkPrompt from '../CloudLinkPrompt';

const mockStart = jest.fn();
const mockNavigate = jest.fn();
const mockShow = jest.fn();
const mockReplace = jest.fn();
let mockQuery = '';
let mockCanManage = true;
let mockRhesisKeyEnabled = true;
let mockStatus: PlatformKeyStatus | undefined;

jest.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(mockQuery),
  useRouter: () => ({ replace: mockReplace }),
  usePathname: () => '/models',
}));

jest.mock('@/components/common/Can', () => ({
  useCan: () => mockCanManage,
  useCanWithStatus: () => ({ allowed: mockCanManage, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => mockCanManage,
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: mockShow }),
}));

jest.mock('@/hooks/usePlatformKey', () => ({
  usePlatformKey: () => ({
    query: { data: mockStatus },
    rhesisKeyEnabled: mockRhesisKeyEnabled,
  }),
}));

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getOAuthClient: () => ({ startCloudLink: mockStart }),
  })),
}));

jest.mock('@/utils/browser-navigation', () => ({
  navigateTo: (url: string) => mockNavigate(url),
}));

const NO_KEY: PlatformKeyStatus = {
  configured: false,
  source: null,
  valid: null,
  polyphemus_authorized: null,
  masked_key: null,
  last_checked_at: null,
};

const WORKING_KEY: PlatformKeyStatus = {
  ...NO_KEY,
  configured: true,
  source: 'organization',
  valid: true,
  masked_key: 'rh-...abcd',
};

const BUTTON = { name: 'Sign in to Rhesis cloud' };

function apiError(status: number, detail: string) {
  return Object.assign(new Error(`API error: ${status} - ${detail}`), {
    status,
    data: { detail },
  });
}

function renderPrompt(theme = THEME_MODES[0][1]) {
  return render(<CloudLinkPrompt />, { wrapper: themeWrapper(theme) });
}

beforeEach(() => {
  mockStart.mockReset();
  mockNavigate.mockReset().mockReturnValue(true);
  mockShow.mockReset();
  mockReplace.mockReset();
  mockQuery = '';
  mockCanManage = true;
  mockRhesisKeyEnabled = true;
  mockStatus = NO_KEY;
});

describe('CloudLinkPrompt', () => {
  it.each<[string, () => void, boolean]>([
    ['with no working key', () => {}, true],
    [
      'when the stored key does not validate',
      () => (mockStatus = { ...WORKING_KEY, valid: false }),
      true,
    ],
    ['when the key works', () => (mockStatus = WORKING_KEY), false],
    [
      'with a working key when the URL asks',
      () => {
        mockStatus = WORKING_KEY;
        mockQuery = 'link=cloud';
      },
      true,
    ],
    ['without platform:manage', () => (mockCanManage = false), false],
    [
      'when the platform routes are off',
      () => {
        mockRhesisKeyEnabled = false;
        mockStatus = undefined;
      },
      false,
    ],
  ])('decides whether to offer the sign-in %s', (_name, arrange, shown) => {
    arrange();
    renderPrompt();
    expect(screen.queryByRole('button', BUTTON) !== null).toBe(shown);
    expect(mockStart).not.toHaveBeenCalled();
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it('starts the sign-in and goes to the cloud', async () => {
    mockStart.mockResolvedValue({
      authorize_url: 'https://app.rhesis.ai/oauth/authorize?client_id=x',
    });
    renderPrompt();

    await userEvent.click(screen.getByRole('button', BUTTON));

    await waitFor(() =>
      expect(mockNavigate).toHaveBeenCalledWith(
        'https://app.rhesis.ai/oauth/authorize?client_id=x'
      )
    );
  });

  it('says when Rhesis cloud cannot be reached', async () => {
    mockStart.mockRejectedValue(apiError(502, 'Rhesis cloud did not answer.'));
    renderPrompt();

    await userEvent.click(screen.getByRole('button', BUTTON));

    expect(
      await screen.findByText('Rhesis cloud did not answer.')
    ).toBeInTheDocument();
    expect(screen.getByRole('button', BUTTON)).toBeEnabled();
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it('says so and lets the user retry when the URL is refused', async () => {
    mockStart.mockResolvedValue({ authorize_url: 'javascript:alert(1)' });
    mockNavigate.mockReturnValue(false);
    renderPrompt();

    await userEvent.click(screen.getByRole('button', BUTTON));

    expect(
      await screen.findByText(
        'Could not reach Rhesis cloud. Check your connection and try again.'
      )
    ).toBeInTheDocument();
    expect(screen.getByRole('button', BUTTON)).toBeEnabled();
  });

  it('says when the feature is off on this instance', async () => {
    mockStart.mockRejectedValue(apiError(404, 'Not Found'));
    renderPrompt();

    await userEvent.click(screen.getByRole('button', BUTTON));

    expect(
      await screen.findByText(
        'Signing in to Rhesis cloud is turned off on this instance.'
      )
    ).toBeInTheDocument();
  });

  it('confirms a linked instance and clears the param', async () => {
    mockStatus = WORKING_KEY;
    mockQuery = 'cloud_link=linked';
    renderPrompt();

    await waitFor(() =>
      expect(mockShow).toHaveBeenCalledWith(
        expect.stringContaining('Signed in to Rhesis cloud'),
        { severity: 'success' }
      )
    );
    expect(mockReplace).toHaveBeenCalledWith('/models', { scroll: false });
  });

  it('reports a failed link, keeping other params', async () => {
    mockQuery = 'cloud_link=failed&link=cloud';
    mockCanManage = false;
    renderPrompt();

    await waitFor(() =>
      expect(mockShow).toHaveBeenCalledWith(
        expect.stringContaining('Could not sign in to Rhesis cloud'),
        { severity: 'error' }
      )
    );
    expect(mockReplace).toHaveBeenCalledWith('/models?link=cloud', {
      scroll: false,
    });
  });

  describe.each(THEME_MODES)('accessibility in %s mode', (_mode, theme) => {
    it('has no violations with no working key', async () => {
      const { container } = renderPrompt(theme);
      expect(await axe(container)).toHaveNoViolations();
    });

    it('has no violations when asked to link again', async () => {
      mockStatus = WORKING_KEY;
      mockQuery = 'link=cloud';
      const { container } = renderPrompt(theme);
      expect(await axe(container)).toHaveNoViolations();
    });

    it('has no violations after a start error', async () => {
      mockStart.mockRejectedValue(
        apiError(502, 'Rhesis cloud did not answer.')
      );
      const { container } = renderPrompt(theme);
      await userEvent.click(screen.getByRole('button', BUTTON));
      await screen.findByText('Rhesis cloud did not answer.');
      expect(await axe(container)).toHaveNoViolations();
    });
  });
});
