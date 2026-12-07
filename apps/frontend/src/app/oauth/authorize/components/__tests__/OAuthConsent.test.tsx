import React from 'react';
import { render, screen, waitFor } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import { THEME_MODES, themeWrapper } from '@/test/theme-modes';
import OAuthConsent, { readAuthorizeRequest } from '../OAuthConsent';

const mockPreview = jest.fn();
const mockDecide = jest.fn();
const mockNavigate = jest.fn();

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getOAuthClient: () => ({
      previewAuthorize: mockPreview,
      decideAuthorize: mockDecide,
    }),
  })),
}));

jest.mock('@/utils/browser-navigation', () => ({
  ...jest.requireActual('@/utils/browser-navigation'),
  navigateTo: (url: string) => mockNavigate(url),
}));

const REQUEST = {
  client_id: 'https://api.rhesis.ai/oauth/clients/cli.json',
  redirect_uri: 'http://127.0.0.1:53682/callback',
  response_type: 'code',
  code_challenge: 'abc',
  code_challenge_method: 'S256',
  state: 'xyz',
};

const FIRST_PARTY = {
  client: {
    id: REQUEST.client_id,
    host: 'api.rhesis.ai',
    name: 'Rhesis CLI',
    uri: 'https://rhesis.ai',
    first_party: true,
  },
  redirect_uri: REQUEST.redirect_uri,
  scopes: ['full'],
};

const THIRD_PARTY = {
  client: {
    id: 'https://tools.example/client.json',
    host: 'tools.example',
    name: 'Example Tool',
    uri: null,
    first_party: false,
  },
  redirect_uri: 'https://tools.example/callback',
  scopes: ['full'],
};

/** A 400 as `BaseApiClient` throws it. */
function badRequest(description: string) {
  return Object.assign(new Error('API error: 400 - invalid_request'), {
    status: 400,
    data: { error: 'invalid_request', error_description: description },
  });
}

function renderConsent(theme = THEME_MODES[0][1]) {
  return render(<OAuthConsent request={REQUEST} />, {
    wrapper: themeWrapper(theme),
  });
}

beforeEach(() => {
  mockPreview.mockReset();
  mockDecide.mockReset();
  mockNavigate.mockReset();
});

describe('readAuthorizeRequest', () => {
  it('keeps only the authorize parameters that are present', () => {
    const params = new URLSearchParams(
      'client_id=c&redirect_uri=r&scope=full&other=x'
    );
    expect(readAuthorizeRequest(params)).toEqual({
      client_id: 'c',
      redirect_uri: 'r',
      scope: 'full',
    });
  });
});

describe('OAuthConsent', () => {
  it('shows a loading state while it checks the request', () => {
    mockPreview.mockReturnValue(new Promise(() => {}));
    renderConsent();
    expect(screen.getByRole('status')).toHaveTextContent(
      'Checking the sign-in request...'
    );
    expect(mockPreview).toHaveBeenCalledWith(REQUEST);
  });

  it('shows a first-party client without the warning', async () => {
    mockPreview.mockResolvedValue(FIRST_PARTY);
    renderConsent();

    expect(
      await screen.findByRole('heading', {
        name: 'Allow Rhesis CLI to use your account?',
      })
    ).toBeInTheDocument();
    expect(
      screen.getByText('The app says its website is https://rhesis.ai')
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        'Read and change everything you can in your organization'
      )
    ).toBeInTheDocument();
    expect(screen.getByText('127.0.0.1:53682')).toBeInTheDocument();
    expect(screen.queryByText(/not made by Rhesis/)).not.toBeInTheDocument();
  });

  it('warns about a client not made by Rhesis', async () => {
    mockPreview.mockResolvedValue(THIRD_PARTY);
    renderConsent();

    expect(await screen.findByText(/not made by Rhesis/)).toBeInTheDocument();
    // The client's own host, and where it sends you back.
    expect(screen.getAllByText('tools.example')).toHaveLength(2);
  });

  it("names the client's host", async () => {
    mockPreview.mockResolvedValue(FIRST_PARTY);
    renderConsent();

    expect(await screen.findByText('api.rhesis.ai')).toBeInTheDocument();
  });

  it('shows a third-party error with a link instead of redirecting', async () => {
    const target = 'https://tools.example/callback?error=invalid_scope';
    mockPreview.mockResolvedValue({
      redirect_to: target,
      error: 'invalid_scope',
      first_party: false,
    });
    renderConsent();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'made a request Rhesis cannot accept'
    );
    expect(
      screen.getByRole('link', { name: /Tell tools.example/ })
    ).toHaveAttribute('href', target);
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it.each(['javascript:alert(1)', 'data:text/html,x', 'http://evil.example/'])(
    'never sends the browser to %s',
    async target => {
      mockPreview.mockResolvedValue({ redirect_to: target, first_party: true });
      renderConsent();

      expect(await screen.findByRole('alert')).toHaveTextContent(
        'not safe to open'
      );
      expect(screen.queryByRole('link')).not.toBeInTheDocument();
      expect(mockNavigate).not.toHaveBeenCalled();
    }
  );

  it('refuses an unsafe redirect after the decision', async () => {
    mockPreview.mockResolvedValue(FIRST_PARTY);
    mockDecide.mockResolvedValue({ redirect_to: 'javascript:alert(1)' });
    renderConsent();

    await userEvent.click(await screen.findByRole('button', { name: 'Allow' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'not safe to open'
    );
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it('shows a bad client or redirect URI and never redirects', async () => {
    mockPreview.mockRejectedValue(badRequest('Unknown redirect_uri.'));
    renderConsent();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Unknown redirect_uri.'
    );
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it('explains a network failure', async () => {
    mockPreview.mockRejectedValue(new Error('Network error when connecting'));
    renderConsent();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'We could not check this sign-in request.'
    );
  });

  it('follows a redirect the preview asks for', async () => {
    const target = `${REQUEST.redirect_uri}?error=invalid_scope&state=xyz`;
    mockPreview.mockResolvedValue({ redirect_to: target, first_party: true });
    renderConsent();

    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith(target));
    expect(screen.getByRole('status')).toHaveTextContent(
      'Taking you back to 127.0.0.1:53682...'
    );
  });

  it('allows and sends the browser to the code', async () => {
    const target = `${REQUEST.redirect_uri}?code=c1&state=xyz`;
    mockPreview.mockResolvedValue(FIRST_PARTY);
    mockDecide.mockResolvedValue({ redirect_to: target });
    renderConsent();

    await userEvent.click(await screen.findByRole('button', { name: 'Allow' }));

    expect(mockDecide).toHaveBeenCalledWith(REQUEST, true);
    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith(target));
    expect(screen.getByRole('status')).toHaveTextContent('Taking you back');
  });

  it('cancels and sends the browser back with access_denied', async () => {
    const target = `${REQUEST.redirect_uri}?error=access_denied&state=xyz`;
    mockPreview.mockResolvedValue(FIRST_PARTY);
    mockDecide.mockResolvedValue({ redirect_to: target });
    renderConsent();

    await userEvent.click(
      await screen.findByRole('button', { name: 'Cancel' })
    );

    expect(mockDecide).toHaveBeenCalledWith(REQUEST, false);
    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith(target));
  });

  it('shows a decision error and lets the user try again', async () => {
    mockPreview.mockResolvedValue(FIRST_PARTY);
    mockDecide.mockRejectedValue(badRequest('The request expired.'));
    renderConsent();

    await userEvent.click(await screen.findByRole('button', { name: 'Allow' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The request expired.'
    );
    expect(screen.getByRole('button', { name: 'Allow' })).toBeEnabled();
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  describe.each(THEME_MODES)('accessibility in %s mode', (_mode, theme) => {
    it('has no violations while loading', async () => {
      mockPreview.mockReturnValue(new Promise(() => {}));
      const { container } = renderConsent(theme);
      expect(await axe(container)).toHaveNoViolations();
    });

    it('has no violations for a first-party client', async () => {
      mockPreview.mockResolvedValue(FIRST_PARTY);
      const { container } = renderConsent(theme);
      await screen.findByRole('button', { name: 'Allow' });
      expect(await axe(container)).toHaveNoViolations();
    });

    it('has no violations for a third-party client', async () => {
      mockPreview.mockResolvedValue(THIRD_PARTY);
      const { container } = renderConsent(theme);
      await screen.findByText(/not made by Rhesis/);
      expect(await axe(container)).toHaveNoViolations();
    });

    it('has no violations on a third-party error with a link', async () => {
      mockPreview.mockResolvedValue({
        redirect_to: 'https://tools.example/callback?error=invalid_scope',
        first_party: false,
      });
      const { container } = renderConsent(theme);
      await screen.findByRole('link');
      expect(await axe(container)).toHaveNoViolations();
    });

    it('has no violations on a preview error', async () => {
      mockPreview.mockRejectedValue(badRequest('Unknown client.'));
      const { container } = renderConsent(theme);
      await screen.findByRole('alert');
      expect(await axe(container)).toHaveNoViolations();
    });

    it('has no violations on a decision error', async () => {
      mockPreview.mockResolvedValue(FIRST_PARTY);
      mockDecide.mockRejectedValue(badRequest('The request expired.'));
      const { container } = renderConsent(theme);
      await userEvent.click(
        await screen.findByRole('button', { name: 'Allow' })
      );
      await screen.findByRole('alert');
      expect(await axe(container)).toHaveNoViolations();
    });

    it('has no violations while redirecting', async () => {
      mockPreview.mockResolvedValue({
        redirect_to: `${REQUEST.redirect_uri}?error=invalid_scope`,
        first_party: true,
      });
      const { container } = renderConsent(theme);
      await waitFor(() => expect(mockNavigate).toHaveBeenCalled());
      expect(await axe(container)).toHaveNoViolations();
    });
  });
});
