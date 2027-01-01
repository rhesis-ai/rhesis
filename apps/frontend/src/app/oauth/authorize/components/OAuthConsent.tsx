'use client';

import * as React from 'react';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Divider,
  Link,
  Stack,
  Typography,
} from '@mui/material';
import CheckIcon from '@mui/icons-material/Check';
import MoreHorizIcon from '@mui/icons-material/MoreHoriz';
import TerminalIcon from '@mui/icons-material/Terminal';
import WidgetsOutlinedIcon from '@mui/icons-material/WidgetsOutlined';
import { AUTH_SHAPE } from '@/components/auth/authTokens';
import { useAuthStyles } from '@/components/auth/useAuthStyles';
import BrandMark from '@/components/common/BrandMark';
import { useNavigationItems } from '@/contexts/NavigationItemsContext';
import { useQuickStart } from '@/contexts/QuickStartContext';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import {
  isAuthorizeRedirect,
  type AuthorizePreview,
  type AuthorizeRequest,
} from '@/utils/api-client/interfaces/oauth';
import {
  AUTHORIZE_REQUEST_PARAMS,
  OAUTH_SCOPE_DESCRIPTIONS,
  OAuthScope,
  isOAuthScope,
} from '@/constants/oauth';
import { isSafeRedirect, navigateTo } from '@/utils/browser-navigation';
import { handleClientSignOut } from '@/utils/client-auth';
import { oauthErrorMessage } from '@/utils/oauth-errors';
import { RETURN_TO_PARAM, SWITCH_ACCOUNT_PARAM } from '@/utils/return-to';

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

const LOOPBACK_HOSTNAMES = ['127.0.0.1', 'localhost', '[::1]'];

function isOnThisComputer(url: string): boolean {
  try {
    return LOOPBACK_HOSTNAMES.includes(new URL(url).hostname);
  } catch {
    return false;
  }
}

/** Signs out and comes back to this same request once signed in again. */
function switchAccount(): Promise<void> {
  const here = `${window.location.pathname}${window.location.search}`;
  const query = new URLSearchParams({
    [RETURN_TO_PARAM]: here,
    // The home page signs out again if this sign-out failed.
    force_logout: 'true',
    [SWITCH_ACCOUNT_PARAM]: 'true',
  });
  return handleClientSignOut(undefined, `/?${query}`);
}

function scopeSentence(scope: string): string {
  return isOAuthScope(scope) ? OAUTH_SCOPE_DESCRIPTIONS[scope] : scope;
}

const MARK_SIZE = 48;

/** The brand mark, joined to the app's icon once the app is known. */
function ConsentMarks({ firstParty }: { firstParty?: boolean }) {
  const { tokens } = useAuthStyles();
  const { branding } = useNavigationItems();
  const AppIcon = firstParty ? TerminalIcon : WidgetsOutlinedIcon;
  return (
    <Stack
      direction="row"
      spacing={1.5}
      sx={{ alignItems: 'center', justifyContent: 'center' }}
    >
      <BrandMark
        src={branding?.iconUrl}
        size={MARK_SIZE}
        alt={branding?.productName ?? 'Rhesis AI'}
        priority
      />
      {firstParty !== undefined && (
        <>
          <MoreHorizIcon aria-hidden sx={{ color: tokens.muted }} />
          <Box
            sx={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              width: MARK_SIZE,
              height: MARK_SIZE,
              borderRadius: AUTH_SHAPE.input,
              bgcolor: tokens.chip,
              border: 1,
              borderColor: tokens.hairline,
              color: tokens.ink,
            }}
          >
            <AppIcon aria-hidden />
          </Box>
        </>
      )}
    </Stack>
  );
}

function ConsentCard({ children }: { children: React.ReactNode }) {
  const { tokens } = useAuthStyles();
  return (
    <Stack
      divider={<Divider sx={{ borderColor: tokens.hairline }} />}
      spacing={2.5}
      sx={{
        p: { xs: 2.5, sm: 4 },
        bgcolor: tokens.surface,
        border: 1,
        borderColor: tokens.hairline,
        borderRadius: AUTH_SHAPE.card,
        boxShadow: tokens.cardShadow,
      }}
    >
      {children}
    </Stack>
  );
}

interface OAuthConsentProps {
  request: AuthorizeRequest;
}

/**
 * The OAuth consent page. Asks the backend whether the request is valid, then
 * lets the user allow or cancel it. The backend decides where the browser goes
 * next; a bad client or redirect URI is shown here and never redirected to.
 */
export default function OAuthConsent({ request }: OAuthConsentProps) {
  const {
    tokens,
    heading,
    subheading,
    body,
    primaryButton,
    outlinedButton,
    quietLink,
  } = useAuthStyles();
  // Quick Start has one account and signs straight back in to it.
  const canSwitchAccount = !useQuickStart();
  const [state, setState] = React.useState<ConsentState>({ kind: 'loading' });
  const [deciding, setDeciding] = React.useState<boolean | null>(null);
  const [switching, setSwitching] = React.useState(false);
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
        spacing={3}
        sx={{ alignItems: 'center' }}
      >
        <ConsentMarks />
        <CircularProgress aria-hidden="true" />
        <Typography sx={body}>{message}</Typography>
      </Stack>
    );
  }

  if (state.kind === 'error') {
    return (
      <Stack spacing={3}>
        <ConsentMarks />
        <Typography component="h1" sx={{ ...heading, textAlign: 'center' }}>
          This sign-in can&apos;t continue
        </Typography>
        <ConsentCard>
          <Stack spacing={2}>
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
        </ConsentCard>
      </Stack>
    );
  }

  const { account, client, redirect_uri: redirectUri, scopes } = state.preview;
  const redirectHost = hostOf(redirectUri) ?? redirectUri;
  const busy = deciding !== null || switching;
  // A linked local instance isn't in the signed-in apps list.
  const listedAsSignedIn = !scopes.includes(OAuthScope.MODELS);

  return (
    <Stack spacing={3}>
      <ConsentMarks firstParty={client.first_party} />
      <Box sx={{ textAlign: 'center' }}>
        <Typography
          component="h1"
          sx={{ ...heading, overflowWrap: 'anywhere', textWrap: 'balance' }}
        >
          {client.name} wants to use your account
        </Typography>
        {!client.first_party && (
          <>
            <Typography sx={{ ...body, wordBreak: 'break-all' }}>
              From <strong>{client.host}</strong>
            </Typography>
            {client.uri && (
              // Self-declared by the app, unlike the host above.
              <Typography sx={{ ...subheading, wordBreak: 'break-all' }}>
                The app says its website is {client.uri}
              </Typography>
            )}
          </>
        )}
      </Box>

      <ConsentCard>
        <Box>
          {account.organization && (
            <Typography
              sx={{
                ...body,
                fontWeight: 600,
                color: tokens.ink,
                overflowWrap: 'anywhere',
              }}
            >
              {account.organization}
            </Typography>
          )}
          <Stack
            direction="row"
            useFlexGap
            sx={{
              flexWrap: 'wrap',
              alignItems: 'baseline',
              justifyContent: 'space-between',
              columnGap: 2,
            }}
          >
            <Typography sx={{ ...body, overflowWrap: 'anywhere' }}>
              {account.email}
            </Typography>
            {canSwitchAccount && (
              <Link
                component="button"
                type="button"
                disabled={busy}
                onClick={() => {
                  setSwitching(true);
                  void switchAccount();
                }}
                sx={{ ...quietLink, textDecoration: 'underline' }}
              >
                Use another account
              </Link>
            )}
          </Stack>
        </Box>

        <Box>
          <Typography component="h2" sx={{ ...body, fontWeight: 600 }}>
            It will be able to
          </Typography>
          <Box component="ul" sx={{ ...body, m: 0, p: 0, listStyle: 'none' }}>
            {scopes.map(scope => (
              <Box
                key={scope}
                component="li"
                sx={{ display: 'flex', gap: 1, mt: 1 }}
              >
                <CheckIcon
                  aria-hidden
                  fontSize="small"
                  sx={{ color: tokens.accent }}
                />
                {scopeSentence(scope)}
              </Box>
            ))}
          </Box>
        </Box>

        <Stack spacing={2}>
          {!client.first_party && (
            <Alert severity="warning">
              This app is not made by Rhesis. Approve only if you started this
              sign-in.
            </Alert>
          )}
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
      </ConsentCard>

      <Box sx={{ textAlign: 'center' }}>
        <Typography sx={{ ...subheading, overflowWrap: 'anywhere' }}>
          {isOnThisComputer(redirectUri) ? (
            <>
              You&apos;ll return to the app on this computer (
              <strong>{redirectHost}</strong>).
            </>
          ) : (
            <>
              You&apos;ll return to <strong>{redirectHost}</strong>.
            </>
          )}
        </Typography>
        {listedAsSignedIn && (
          <Typography sx={subheading}>
            You can remove access any time under API Tokens.
          </Typography>
        )}
      </Box>
    </Stack>
  );
}
