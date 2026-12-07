import React from 'react';
import { render, screen, waitFor, within } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import { THEME_MODES, themeWrapper } from '@/test/theme-modes';
import type { OAuthGrant } from '@/utils/api-client/interfaces/oauth';
import SignedInAppsSection from '../SignedInAppsSection';

const mockList = jest.fn();
const mockRevoke = jest.fn();
const mockShow = jest.fn();

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getOAuthClient: () => ({
      listGrants: mockList,
      revokeGrant: mockRevoke,
    }),
  })),
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: mockShow }),
}));

const CLI: OAuthGrant = {
  id: 'g-1',
  client_id: 'https://api.rhesis.ai/oauth/clients/cli.json',
  client_name: 'Rhesis CLI',
  scope: 'full',
  created_at: '2026-12-01T10:00:00Z',
  last_used_at: '2026-12-06T09:30:00Z',
};

const TOOL: OAuthGrant = {
  id: 'g-2',
  client_id: 'https://tools.example/client.json',
  client_name: 'Example Tool',
  scope: 'read',
  created_at: '2026-12-02T10:00:00Z',
  last_used_at: null,
};

function renderSection(theme = THEME_MODES[0][1]) {
  return render(<SignedInAppsSection />, { wrapper: themeWrapper(theme) });
}

beforeEach(() => {
  mockList.mockReset();
  mockRevoke.mockReset();
  mockShow.mockReset();
});

describe('SignedInAppsSection', () => {
  it('lists the signed-in apps', async () => {
    mockList.mockResolvedValue([CLI, TOOL]);
    renderSection();

    const table = await screen.findByRole('table', { name: 'Signed-in apps' });
    const rows = within(table).getAllByRole('row');
    expect(rows).toHaveLength(3);
    expect(within(rows[1]).getByText('Rhesis CLI')).toBeInTheDocument();
    expect(within(rows[1]).getByText('Full access')).toBeInTheDocument();
    expect(within(rows[2]).getByText('Read only')).toBeInTheDocument();
    expect(within(rows[2]).getByText('Never')).toBeInTheDocument();
  });

  it('shows the empty state', async () => {
    mockList.mockResolvedValue([]);
    renderSection();

    expect(
      await screen.findByText(/No apps are signed in with your account/)
    ).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('shows a load error', async () => {
    mockList.mockRejectedValue(new Error('API error: 500 - Boom'));
    renderSection();

    expect(await screen.findByRole('alert')).toHaveTextContent('Boom');
  });

  it('signs an app out after confirming, then refreshes', async () => {
    mockList.mockResolvedValueOnce([CLI, TOOL]).mockResolvedValueOnce([TOOL]);
    mockRevoke.mockResolvedValue(undefined);
    renderSection();

    await userEvent.click(
      await screen.findByRole('button', { name: 'Sign out Rhesis CLI' })
    );
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveTextContent('Sign out Rhesis CLI?');
    expect(mockRevoke).not.toHaveBeenCalled();

    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Sign out' })
    );

    expect(mockRevoke).toHaveBeenCalledWith('g-1');
    await waitFor(() =>
      expect(screen.queryByText('Rhesis CLI')).not.toBeInTheDocument()
    );
    expect(mockList).toHaveBeenCalledTimes(2);
    expect(mockShow).toHaveBeenCalledWith('Signed out Rhesis CLI.', {
      severity: 'success',
    });
  });

  it('keeps the app when the user cancels', async () => {
    mockList.mockResolvedValue([CLI]);
    renderSection();

    await userEvent.click(
      await screen.findByRole('button', { name: 'Sign out Rhesis CLI' })
    );
    const dialog = await screen.findByRole('alertdialog');
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Cancel' })
    );

    expect(mockRevoke).not.toHaveBeenCalled();
  });

  describe.each(THEME_MODES)('accessibility in %s mode', (_mode, theme) => {
    it('has no violations while loading', async () => {
      mockList.mockReturnValue(new Promise(() => {}));
      const { container } = renderSection(theme);
      expect(await axe(container)).toHaveNoViolations();
    });

    it('has no violations with a list', async () => {
      mockList.mockResolvedValue([CLI, TOOL]);
      const { container } = renderSection(theme);
      await screen.findByRole('table');
      expect(await axe(container)).toHaveNoViolations();
    });

    it('has no violations when empty', async () => {
      mockList.mockResolvedValue([]);
      const { container } = renderSection(theme);
      await screen.findByText(/No apps are signed in/);
      expect(await axe(container)).toHaveNoViolations();
    });

    it('has no violations with the confirm dialog open', async () => {
      mockList.mockResolvedValue([CLI]);
      renderSection(theme);
      await userEvent.click(
        await screen.findByRole('button', { name: 'Sign out Rhesis CLI' })
      );
      await screen.findByRole('alertdialog');
      expect(await axe(document.body)).toHaveNoViolations();
    });
  });
});
