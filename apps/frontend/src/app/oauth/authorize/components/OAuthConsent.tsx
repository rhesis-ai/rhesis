'use client';

import * as React from 'react';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Link,
  Stack,
  Typography,
} from '@mui/material';
import { useAuthStyles } from '@/components/auth/useAuthStyles';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import {
  isAuthorizeRedirect,
  type AuthorizePreview,
  type AuthorizeRequest,
} from '@/utils/api-client/interfaces/oauth';
import {
  AUTHORIZE_REQUEST_PARAMS,
  OAUTH_SCOPE_DESCRIPTIONS,
  isOAuthScope,
} from '@/constants/oauth';
import { isSafeRedirect, navigateTo } from '@/utils/browser-navigation';
import { oauthErrorMessage } from '@/utils/oauth-errors';

const PREVIEW_FALLBACK =
  'We could not check this sign-in request. Check your connection and reload the page.';
const DECISION_FALLBACK =
  'We could not finish this sign-in. Check your connection and try again.';

const UNSAFE_REDIRECT =
  'This app asked to send you to an address that is not safe to open.';
const CLIENT_REQUEST_ERROR =
  'The app that sent you here made a request Rhesis cannot accept.';

type ConsentState =
  | { kind: 'loading' }
  | { kind: 'error'; message: string; returnTo?: string }
  | { kind: 'ready'; preview: AuthorizePreview }
  | { kind: 'redirecting'; host: string | null };

/** Picks the authorize parameters out of the page's query string. */
export function readAuthorizeRequest(
  searchParams: Pick<URLSearchParams, 'get'>
): AuthorizeRequest {
  const request: AuthorizeRequest = {};
  for (const key of AUTHORIZE_REQUEST_PARAMS) {
    const value = searchParams.get(key);
    if (value !== null) request[key] = value;
  }
  return request;
}

function hostOf(url: string): string | null {
  try {
    return new URL(url).host || null;
  } catch {
    return null;
  }
}

function scopeSentence(scope: string): string {
  return isOAuthScope(scope) ? OAUTH_SCOPE_DESCRIPTIONS[scope] : scope;
}

interface OAuthConsentProps {
  request: AuthorizeRequest;
}

/**
 * The OAuth consent card. Asks the backend whether the request is valid, then
 * lets the user allow or cancel it. The backend decides where the browser goes
 * next; a bad client or redirect URI is shown here and never redirected to.
 */
export default function OAuthConsent({ request }: OAuthConsentProps) {
  const { heading, subheading, body, primaryButton, outlinedButton } =
    useAuthStyles();
  const [state, setState] = React.useState<ConsentState>({ kind: 'loading' });
  const [deciding, setDeciding] = React.useState<boolean | null>(null);
  const [decisionError, setDecisionError] = React.useState<string | null>(null);

  // Stable across renders so the preview runs once per request.
  const requestKey = JSON.stringify(request);

  React.useEffect(() => {
    let cancelled = false;
    const parsed = JSON.parse(requestKey) as AuthorizeRequest;
    setState({ kind: 'loading' });

    new ApiClientFactory()
      .getOAuthClient()
      .previewAuthorize(parsed)
      .then(response => {
        if (cancelled) return;
        if (isAuthorizeRedirect(response)) {
          const safe = isSafeRedirect(response.redirect_to);
          // Only our own clients get sent back without a click.
          if (response.first_party && safe) {
            setState({
              kind: 'redirecting',
              host: hostOf(response.redirect_to),
            });
            navigateTo(response.redirect_to);
            return;
          }
          setState({
            kind: 'error',
            message: safe ? CLIENT_REQUEST_ERROR : UNSAFE_REDIRECT,
            returnTo: safe ? response.redirect_to : undefined,
          });
          return;
        }
        setState({ kind: 'ready', preview: response });
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        setState({
          kind: 'error',
          message: oauthErrorMessage(error, PREVIEW_FALLBACK),
        });
      });

    return () => {
      cancelled = true;
    };
  }, [requestKey]);

  const decide = async (approve: boolean) => {
    setDeciding(approve);
    setDecisionError(null);
    try {
      const { redirect_to } = await new ApiClientFactory()
        .getOAuthClient()
        .decideAuthorize(request, approve);
      if (!isSafeRedirect(redirect_to)) {
        setState({ kind: 'error', message: UNSAFE_REDIRECT });
        return;
      }
      setState({ kind: 'redirecting', host: hostOf(redirect_to) });
      navigateTo(redirect_to);
    } catch (error) {
      setDecisionError(oauthErrorMessage(error, DECISION_FALLBACK));
      setDeciding(null);
    }
  };

  if (state.kind === 'loading' || state.kind === 'redirecting') {
    const message =
      state.kind === 'loading'
        ? 'Checking the sign-in request...'
        : state.host
          ? `Taking you back to ${state.host}...`
          : 'Taking you back to the app...';
    return (
      <Stack
        role="status"
        aria-live="polite"
        spacing={2}
        sx={{ alignItems: 'center', py: 2 }}
      >
        <CircularProgress aria-hidden="true" />
        <Typography sx={body}>{message}</Typography>
      </Stack>
    );
  }

  if (state.kind === 'error') {
    return (
      <Stack spacing={2}>
        <Typography component="h2" sx={heading}>
          This sign-in can&apos;t continue
        </Typography>
        <Alert severity="error">{state.message}</Alert>
        <Typography sx={body}>
          Go back to the app you came from and start the sign-in again.
        </Typography>
        {state.returnTo && (
          <Typography sx={body}>
            <Link href={state.returnTo} rel="noopener noreferrer">
              Tell {hostOf(state.returnTo) ?? 'the app'} the sign-in failed
            </Link>
          </Typography>
        )}
      </Stack>
    );
  }

  const { client, redirect_uri: redirectUri, scopes } = state.preview;
  const redirectHost = hostOf(redirectUri) ?? redirectUri;
  const busy = deciding !== null;

  return (
    <Stack spacing={2.5}>
      <Box>
        <Typography component="h2" sx={heading}>
          Allow {client.name} to use your account?
        </Typography>
        <Typography sx={{ ...body, wordBreak: 'break-all' }}>
          From{' '}
          <Box component="strong" sx={{ wordBreak: 'break-all' }}>
            {client.host}
          </Box>
        </Typography>
        {client.uri && (
          // Self-declared by the app, unlike the host above.
          <Typography sx={{ ...subheading, wordBreak: 'break-all' }}>
            The app says its website is {client.uri}
          </Typography>
        )}
      </Box>

      {!client.first_party && (
        <Alert severity="warning">
          This app is not made by Rhesis. Approve only if you started this
          sign-in.
        </Alert>
      )}

      <Box>
        <Typography component="h3" sx={{ ...body, fontWeight: 600 }}>
          It will be able to
        </Typography>
        <Box component="ul" sx={{ ...body, m: 0, pl: 2.5 }}>
          {scopes.map(scope => (
            <li key={scope}>{scopeSentence(scope)}</li>
          ))}
        </Box>
      </Box>

      <Typography sx={body}>
        After you choose, you go back to{' '}
        <Box component="strong" sx={{ wordBreak: 'break-all' }}>
          {redirectHost}
        </Box>
        .
      </Typography>

      {decisionError && <Alert severity="error">{decisionError}</Alert>}

      <Stack direction="row" spacing={1.5}>
        <Button
          variant="outlined"
          fullWidth
          disabled={busy}
          onClick={() => decide(false)}
          sx={outlinedButton}
        >
          Cancel
        </Button>
        <Button
          variant="contained"
          fullWidth
          disabled={busy}
          onClick={() => decide(true)}
          sx={primaryButton}
          startIcon={
            deciding === true ? (
              <CircularProgress size="1em" color="inherit" aria-hidden />
            ) : undefined
          }
        >
          Allow
        </Button>
      </Stack>
    </Stack>
  );
}
