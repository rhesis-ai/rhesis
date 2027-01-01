'use client';

import {
  Box,
  Typography,
  Button,
  Divider,
  TextField,
  CircularProgress,
  Alert,
  Tooltip,
  IconButton,
  InputAdornment,
  Link as MuiLink,
} from '@mui/material';
import GoogleIcon from '@mui/icons-material/Google';
import GitHubIcon from '@mui/icons-material/GitHub';
import EmailIcon from '@mui/icons-material/Email';
import LockIcon from '@mui/icons-material/Lock';
import AutoFixHighIcon from '@mui/icons-material/AutoFixHigh';
import ArrowBackIcon from '@mui/icons-material/ArrowBack';
import VisibilityIcon from '@mui/icons-material/Visibility';
import VisibilityOffIcon from '@mui/icons-material/VisibilityOff';
import Link from 'next/link';
import { useState, useEffect, useRef } from 'react';
import { signIn } from 'next-auth/react';
import { getBaseUrl } from '../../utils/url-resolver';
import {
  RETURN_TO_PARAM,
  SWITCH_ACCOUNT_PARAM,
  goToReturnTo,
  safeReturnTo,
  withReturnTo,
} from '@/utils/return-to';
import {
  DEFAULT_PASSWORD_POLICY,
  validatePassword,
} from '../../utils/validation';
import { AUTH_FONT_SANS } from './authTokens';
import { useAuthStyles } from './useAuthStyles';
import { useNavigationItems } from '@/contexts/NavigationItemsContext';
import { DEFAULT_PRODUCT_NAME } from '@/config/branding';
import { EMAIL_NOT_VERIFIED, EMAIL_UNDELIVERABLE } from '@/constants/auth';
import CheckEmailPanel from './CheckEmailPanel';
import { rem } from '@/styles/theme-constants';

interface ProviderInfo {
  name: string;
  display_name: string;
  type: 'oauth' | 'credentials';
  enabled: boolean;
  login_url?: string;
}

/**
 * Where an OAuth/SSO button sends the browser: the backend login route through
 * the same-origin BFF, so the handshake cookie lands on this origin.
 */
export function oauthLoginUrl(
  provider: Pick<ProviderInfo, 'name' | 'login_url'>,
  returnTo: string,
  switchAccount = false
): string {
  // String join, not `new URL(path, base)`: an absolute path would drop `/api/backend`.
  const path = provider.login_url ?? `/auth/login/${provider.name}`;
  const url = new URL(`${getBaseUrl()}${path}`);
  url.searchParams.set(RETURN_TO_PARAM, returnTo);
  if (switchAccount) url.searchParams.set(SWITCH_ACCOUNT_PARAM, 'true');
  return url.toString();
}

/** Where the user was heading, as the page's URL says it. */
function requestedReturnTo(): string | undefined {
  const query = new URLSearchParams(window.location.search);
  return query.get(RETURN_TO_PARAM) ?? undefined;
}

/** A sign-in or sign-up link that keeps where the user was heading. */
function keepReturnTo(path: string): string {
  return withReturnTo(path, requestedReturnTo());
}

interface PasswordPolicy {
  min_length: number;
  max_length: number;
  min_strength_score: number;
}

interface AuthFormProps {
  /** If true, show registration form instead of login */
  isRegistration?: boolean;
}

export default function AuthForm({ isRegistration = false }: AuthFormProps) {
  const {
    tokens: t,
    heading,
    subheading,
    primaryButton: primaryButtonSx,
    outlinedButton: outlinedButtonSx,
    field: fieldSx,
    quietLink: quietLinkSx,
  } = useAuthStyles();
  // Sign-in is unauthenticated, so this is the deployment's BRAND_PRODUCT_NAME
  // rather than an organisation's — there is no organisation yet to resolve.
  const { branding } = useNavigationItems();
  const productName = branding?.productName ?? DEFAULT_PRODUCT_NAME;

  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  // Matches the backend default; the backend enforces the flag either way.
  const [registrationEnabled, setRegistrationEnabled] = useState(true);
  const [passwordPolicy, setPasswordPolicy] = useState<PasswordPolicy | null>(
    null
  );
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Email/password form state
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [name, setName] = useState('');
  const [formLoading, setFormLoading] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  // Magic link state
  const [showMagicLink, setShowMagicLink] = useState(false);
  const [magicLinkSent, setMagicLinkSent] = useState(false);

  // Email form expanded state (login only — registration always shows form)
  const [showEmailForm, setShowEmailForm] = useState(false);

  // Migration state: set when a migrated Auth0 user has no password
  const [needsPasswordReset, setNeedsPasswordReset] = useState(false);

  // Set when the backend refuses a sign-in until the email is verified
  const [verificationIssue, setVerificationIssue] = useState<
    typeof EMAIL_NOT_VERIFIED | typeof EMAIL_UNDELIVERABLE | null
  >(null);
  const [resendState, setResendState] = useState<'idle' | 'sent' | 'failed'>(
    'idle'
  );

  // Set after a sign-up whose account is locked until the email is verified
  const [awaitingVerification, setAwaitingVerification] = useState(false);

  // Password visibility toggle
  const [showPassword, setShowPassword] = useState(false);
  const passwordInputRef = useRef<HTMLInputElement>(null);

  const handleTogglePasswordVisibility = () => {
    const input = passwordInputRef.current;
    const cursorPosition = input?.selectionStart ?? 0;

    setShowPassword(!showPassword);

    // Restore cursor position after state update
    setTimeout(() => {
      if (input) {
        input.setSelectionRange(cursorPosition, cursorPosition);
      }
    }, 0);
  };

  useEffect(() => {
    const fetchProviders = async () => {
      try {
        const searchParams = new URLSearchParams(window.location.search);
        const org = searchParams.get('org');
        // Use the Next.js proxy route (/api/auth-config) so the browser makes a
        // same-origin request — avoids CORS when the frontend runs on localhost
        // against a remote backend (e.g. dev-api.rhesis.ai).
        let url = '/api/auth-config';
        if (org) {
          url += `?org=${encodeURIComponent(org)}`;
        }
        const response = await fetch(url);
        if (!response.ok) {
          throw new Error('Failed to fetch providers');
        }
        const data = await response.json();
        setProviders(data.providers || []);
        setRegistrationEnabled(data.registration_enabled ?? true);
        setPasswordPolicy(data.password_policy || null);
      } catch (err) {
        console.error('Error fetching providers:', err);
        setError('Failed to load authentication options');
      } finally {
        setLoading(false);
      }
    };

    fetchProviders();
  }, []);

  const handleOAuthLogin = async (provider: ProviderInfo) => {
    const searchParams = new URLSearchParams(window.location.search);
    const returnTo = safeReturnTo(searchParams.get(RETURN_TO_PARAM));
    const switchAccount = searchParams.get(SWITCH_ACCOUNT_PARAM) === 'true';

    window.location.href = oauthLoginUrl(provider, returnTo, switchAccount);
  };

  const handleEmailSubmit = (e: React.FormEvent) => {
    e.preventDefault();

    if (isRegistration) {
      const policy = passwordPolicy ?? DEFAULT_PASSWORD_POLICY;
      const result = validatePassword(password, policy);
      if (!result.isValid) {
        setFormError(result.message ?? 'Invalid password');
        return;
      }
    }

    void submitCredentials(isRegistration);
  };

  const submitCredentials = async (register: boolean) => {
    setFormLoading(true);
    setFormError(null);
    setVerificationIssue(null);

    try {
      const endpoint = register
        ? `${getBaseUrl()}/auth/register`
        : `${getBaseUrl()}/auth/login/email`;

      const body = register
        ? {
            email,
            password,
            name: name || undefined,
            return_to: requestedReturnTo(),
          }
        : { email, password };

      const response = await fetch(endpoint, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(body),
        credentials: 'include',
      });

      if (!response.ok) {
        const data = await response.json().catch(() => ({}));

        if (response.status === 429) {
          throw new Error(
            'Too many attempts. Please wait a while before trying again.'
          );
        }

        // Check for migrated Auth0 user without a password
        const detail = data.detail;
        if (
          typeof detail === 'object' &&
          detail?.error_code === 'password_not_set'
        ) {
          setNeedsPasswordReset(true);
          setFormError(null);
          setFormLoading(false);
          return;
        }

        if (detail === EMAIL_NOT_VERIFIED || detail === EMAIL_UNDELIVERABLE) {
          setVerificationIssue(detail);
          setResendState('idle');
          setFormError(null);
          setFormLoading(false);
          return;
        }

        const message = typeof detail === 'object' ? detail?.message : detail;
        const fallback = register
          ? 'Registration failed'
          : 'Authentication failed';
        throw new Error(message || fallback);
      }

      const data = await response.json();

      if (data?.verification_required) {
        setAwaitingVerification(true);
        setResendState('idle');
        return;
      }

      // Establish the NextAuth session via a single-use auth code. The
      // exchange (and the refresh token) stays server-side in authorize().
      if (!data?.auth_code) {
        throw new Error(
          register ? 'Registration failed' : 'Authentication failed'
        );
      }

      // Read before signing in: the page around the form redirects as soon as
      // the session appears, and the URL changes with it.
      const returnTo = requestedReturnTo();
      const result = await signIn('credentials', {
        code: data.auth_code,
        redirect: false,
      });

      if (result?.error) {
        throw new Error(result.error);
      }

      goToReturnTo(returnTo);
    } catch (err) {
      setFormError(
        err instanceof Error ? err.message : 'Authentication failed'
      );
    } finally {
      setFormLoading(false);
    }
  };

  const handleResendVerification = async () => {
    try {
      const response = await fetch(`${getBaseUrl()}/auth/resend-verification`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, return_to: requestedReturnTo() }),
      });
      setResendState(response.ok ? 'sent' : 'failed');
    } catch {
      setResendState('failed');
    }
  };

  const handleMagicLink = async (e: React.FormEvent) => {
    e.preventDefault();

    setFormLoading(true);
    setFormError(null);

    try {
      const response = await fetch(`${getBaseUrl()}/auth/magic-link`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, return_to: requestedReturnTo() }),
      });

      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail || 'Failed to send magic link');
      }

      setMagicLinkSent(true);
    } catch (err) {
      setFormError(
        err instanceof Error ? err.message : 'Failed to send magic link'
      );
    } finally {
      setFormLoading(false);
    }
  };

  const getProviderIcon = (providerName: string) => {
    switch (providerName) {
      case 'google':
        return <GoogleIcon />;
      case 'github':
        return <GitHubIcon />;
      case 'email':
        return <EmailIcon />;
      case 'sso':
        return <LockIcon />;
      default:
        return null;
    }
  };

  const oauthProviders = providers.filter(p => p.type === 'oauth' && p.enabled);
  const emailProvider = providers.find(p => p.name === 'email' && p.enabled);
  // The register page is a dead end when the instance is invite-only.
  const registrationClosed = isRegistration && !registrationEnabled;

  if (loading) {
    return (
      <Box
        sx={{
          display: 'flex',
          justifyContent: 'center',
          alignItems: 'center',
          p: 4,
        }}
      >
        <CircularProgress sx={{ color: t.accent }} />
      </Box>
    );
  }

  if (error) {
    return (
      <Box sx={{ p: 2 }}>
        <Alert severity="error">{error}</Alert>
      </Box>
    );
  }

  if (awaitingVerification) {
    const refusals = {
      [EMAIL_NOT_VERIFIED]:
        'Your email is not verified yet. Open the link we sent you first.',
      [EMAIL_UNDELIVERABLE]:
        "We can't deliver email to this address, so it can't be verified. Sign up with another address, or contact support.",
    };
    return (
      <CheckEmailPanel
        email={email}
        problem={verificationIssue ? refusals[verificationIssue] : formError}
        loading={formLoading}
        resendState={resendState}
        onContinue={() => void submitCredentials(false)}
        onResend={
          verificationIssue === EMAIL_UNDELIVERABLE
            ? undefined
            : () => void handleResendVerification()
        }
        onChangeEmail={() => {
          setAwaitingVerification(false);
          setVerificationIssue(null);
          setFormError(null);
        }}
      />
    );
  }

  // Whether the email form is currently showing (expanded or magic link)
  const emailFormActive =
    !isRegistration && (showEmailForm || showMagicLink || magicLinkSent);

  return (
    <Box sx={{ width: '100%', fontFamily: AUTH_FONT_SANS }}>
      <Box
        sx={{
          display: 'flex',
          flexDirection: 'column',
          gap: 2.25,
        }}
      >
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
          <Typography component="h2" sx={heading}>
            {isRegistration ? 'Create your account' : 'Sign in'}
          </Typography>
          <Typography sx={subheading}>
            {isRegistration
              ? `Get started with ${productName}`
              : 'Continue to your workspace.'}
          </Typography>
        </Box>

        {registrationClosed && (
          <Alert severity="info">
            Sign-up is turned off for this instance. Ask an administrator to
            invite you.
          </Alert>
        )}

        {/* ── Initial view: "Continue with email" button ── */}
        {emailProvider && !isRegistration && !emailFormActive && (
          <Button
            variant="contained"
            fullWidth
            size="large"
            startIcon={<EmailIcon />}
            onClick={() => setShowEmailForm(true)}
            sx={primaryButtonSx}
          >
            Continue with email
          </Button>
        )}

        {/* ── Expanded email/password form ── */}
        {emailProvider &&
          !registrationClosed &&
          (isRegistration || showEmailForm) &&
          !showMagicLink &&
          !magicLinkSent && (
            <Box
              component="form"
              onSubmit={handleEmailSubmit}
              sx={{
                display: 'flex',
                flexDirection: 'column',
                gap: 2,
              }}
            >
              {isRegistration && (
                <TextField
                  label="Name"
                  type="text"
                  value={name}
                  onChange={e => setName(e.target.value)}
                  fullWidth
                  size="small"
                  autoComplete="name"
                  sx={fieldSx}
                />
              )}
              <TextField
                label="Email"
                type="email"
                value={email}
                onChange={e => setEmail(e.target.value)}
                required
                fullWidth
                size="small"
                autoComplete="email"
                // eslint-disable-next-line jsx-a11y/no-autofocus -- only once the user asked for the email form
                autoFocus={!isRegistration}
                sx={fieldSx}
              />
              <TextField
                label="Password"
                type={showPassword ? 'text' : 'password'}
                value={password}
                onChange={e => setPassword(e.target.value)}
                required
                fullWidth
                size="small"
                autoComplete={
                  isRegistration ? 'new-password' : 'current-password'
                }
                helperText={
                  isRegistration
                    ? `Minimum ${passwordPolicy?.min_length ?? 12} characters`
                    : undefined
                }
                inputRef={passwordInputRef}
                sx={fieldSx}
                InputProps={{
                  endAdornment: (
                    <InputAdornment position="end">
                      <IconButton
                        aria-label="toggle password visibility"
                        onClick={handleTogglePasswordVisibility}
                        edge="end"
                        size="small"
                        sx={{ color: t.muted }}
                      >
                        {showPassword ? (
                          <VisibilityOffIcon />
                        ) : (
                          <VisibilityIcon />
                        )}
                      </IconButton>
                    </InputAdornment>
                  ),
                }}
              />
              {formError && (
                <Alert severity="error" sx={{ py: 0 }}>
                  {formError}
                </Alert>
              )}

              {verificationIssue === EMAIL_UNDELIVERABLE && (
                <Alert severity="error" sx={{ py: 1 }}>
                  <Typography variant="body2">
                    We can&apos;t deliver email to this address, so it
                    can&apos;t be verified. Sign in with Google or GitHub using
                    this address, or contact support.
                  </Typography>
                </Alert>
              )}

              {verificationIssue === EMAIL_NOT_VERIFIED && (
                <Alert severity="warning" sx={{ py: 1 }}>
                  <Typography variant="body2">
                    {resendState === 'sent' &&
                      'We sent a new verification link. Check your inbox, then sign in again.'}
                    {resendState === 'failed' &&
                      'Could not send a new link. Please wait a while and try again.'}
                    {resendState === 'idle' && (
                      <>
                        Verify your email address to keep using your account.
                        Check your inbox for the link, or{' '}
                        <MuiLink
                          component="button"
                          type="button"
                          color="inherit"
                          onClick={() => void handleResendVerification()}
                          sx={{ font: 'inherit', verticalAlign: 'baseline' }}
                        >
                          send a new one
                        </MuiLink>
                        .
                      </>
                    )}
                  </Typography>
                </Alert>
              )}

              {/* Migration guidance for Auth0 users without a password */}
              {needsPasswordReset && (
                <Alert severity="warning" sx={{ py: 1 }}>
                  <Typography variant="body2">
                    Your account has been migrated and needs a new password. You
                    can{' '}
                    <Tooltip
                      title="We'll send you a link to sign in without a password"
                      arrow
                    >
                      <MuiLink
                        component="button"
                        type="button"
                        color="inherit"
                        onClick={() => {
                          setNeedsPasswordReset(false);
                          setShowMagicLink(true);
                        }}
                        sx={{ font: 'inherit', verticalAlign: 'baseline' }}
                      >
                        sign in with a link
                      </MuiLink>
                    </Tooltip>{' '}
                    or{' '}
                    <Tooltip
                      title="Set a new password via email to use password login"
                      arrow
                    >
                      <Link
                        href={keepReturnTo('/auth/forgot-password')}
                        style={{ color: 'inherit' }}
                      >
                        reset your password
                      </Link>
                    </Tooltip>
                    .
                  </Typography>
                </Alert>
              )}

              <Button
                type="submit"
                variant="contained"
                fullWidth
                size="large"
                disabled={formLoading}
                startIcon={
                  formLoading ? (
                    <CircularProgress size={20} color="inherit" />
                  ) : undefined
                }
                sx={primaryButtonSx}
              >
                {isRegistration ? 'Create Account' : 'Sign in'}
              </Button>

              {/* Forgot password & magic link (login only) */}
              {!isRegistration && (
                <Box
                  sx={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                  }}
                >
                  <Box
                    component={Link}
                    href={keepReturnTo('/auth/forgot-password')}
                    sx={quietLinkSx}
                  >
                    Forgot password?
                  </Box>
                  <Tooltip
                    title="We'll send you a link to sign in without typing your password"
                    arrow
                  >
                    <Box
                      component="a"
                      href="#"
                      onClick={(e: React.MouseEvent) => {
                        e.preventDefault();
                        setShowMagicLink(true);
                        setFormError(null);
                      }}
                      sx={quietLinkSx}
                    >
                      Email me a link
                    </Box>
                  </Tooltip>
                </Box>
              )}
            </Box>
          )}

        {/* ── Magic Link Form ── */}
        {emailProvider && showMagicLink && !magicLinkSent && (
          <Box
            component="form"
            onSubmit={handleMagicLink}
            sx={{
              display: 'flex',
              flexDirection: 'column',
              gap: 2,
            }}
          >
            <Typography
              sx={{
                fontFamily: AUTH_FONT_SANS,
                fontSize: rem(14),
                color: t.muted,
              }}
            >
              Enter your email and we&apos;ll send you a link to sign in
              instantly.
            </Typography>
            <TextField
              label="Email"
              type="email"
              value={email}
              onChange={e => setEmail(e.target.value)}
              required
              fullWidth
              size="small"
              autoComplete="email"
              // eslint-disable-next-line jsx-a11y/no-autofocus -- the user just opened this form
              autoFocus
              sx={fieldSx}
            />
            {formError && (
              <Alert severity="error" sx={{ py: 0 }}>
                {formError}
              </Alert>
            )}
            <Button
              type="submit"
              variant="contained"
              fullWidth
              size="large"
              disabled={formLoading}
              startIcon={
                formLoading ? (
                  <CircularProgress size={20} color="inherit" />
                ) : (
                  <AutoFixHighIcon />
                )
              }
              sx={primaryButtonSx}
            >
              Email me a link
            </Button>
            <Box
              component="a"
              href="#"
              onClick={(e: React.MouseEvent) => {
                e.preventDefault();
                setShowMagicLink(false);
                setFormError(null);
              }}
              sx={{ ...quietLinkSx, textAlign: 'center' }}
            >
              Sign in with password instead
            </Box>
          </Box>
        )}

        {/* ── Magic Link Sent Confirmation ── */}
        {magicLinkSent && (
          <Box
            sx={{
              display: 'flex',
              flexDirection: 'column',
              gap: 1.5,
              alignItems: 'center',
              textAlign: 'center',
            }}
          >
            <EmailIcon sx={{ fontSize: rem(44), color: t.accent }} />
            <Typography
              sx={{
                fontFamily: AUTH_FONT_SANS,
                fontSize: rem(16),
                fontWeight: 600,
                color: t.ink,
              }}
            >
              Check your email!
            </Typography>
            <Typography
              sx={{
                fontFamily: AUTH_FONT_SANS,
                fontSize: rem(14),
                color: t.muted,
              }}
            >
              We&apos;ve sent a sign-in link to <strong>{email}</strong>. Click
              the link in the email to sign in.
            </Typography>
            <Button
              variant="text"
              size="small"
              onClick={() => {
                setMagicLinkSent(false);
                setShowMagicLink(false);
                setFormError(null);
              }}
              sx={{ textTransform: 'none', color: t.muted }}
            >
              Back to sign in
            </Button>
          </Box>
        )}

        {/* ── OAuth Providers (hidden when email form is active) ── */}
        {oauthProviders.length > 0 &&
          !emailFormActive &&
          !registrationClosed && (
            <>
              {emailProvider && (
                <Divider sx={{ borderColor: t.hairline }}>
                  <Typography
                    sx={{
                      fontFamily: AUTH_FONT_SANS,
                      fontSize: rem(12),
                      color: t.muted,
                    }}
                  >
                    or
                  </Typography>
                </Divider>
              )}

              <Box
                sx={{
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 1.25,
                }}
              >
                {oauthProviders.map(provider => (
                  <Button
                    key={provider.name}
                    variant="outlined"
                    fullWidth
                    size="large"
                    startIcon={getProviderIcon(provider.name)}
                    onClick={() => handleOAuthLogin(provider)}
                    sx={outlinedButtonSx}
                  >
                    Continue with {provider.display_name}
                  </Button>
                ))}
              </Box>
            </>
          )}

        {/* ── Create account (expanded email form only, login) ── */}
        {!isRegistration &&
          registrationEnabled &&
          emailFormActive &&
          !magicLinkSent && (
            <>
              <Divider sx={{ borderColor: t.hairline }}>
                <Typography
                  sx={{
                    fontFamily: AUTH_FONT_SANS,
                    fontSize: rem(12),
                    color: t.muted,
                  }}
                >
                  or
                </Typography>
              </Divider>

              <Button
                variant="outlined"
                fullWidth
                size="large"
                component={Link}
                href={keepReturnTo('/auth/register')}
                sx={outlinedButtonSx}
              >
                Create an account
              </Button>
            </>
          )}

        {/* ── Already have an account (registration only) ── */}
        {isRegistration && (
          <Typography
            sx={{
              fontFamily: AUTH_FONT_SANS,
              fontSize: rem(13),
              textAlign: 'center',
              color: t.muted,
            }}
          >
            Already have an account?{' '}
            <Link
              href={keepReturnTo('/')}
              style={{ color: t.accent, fontWeight: 600 }}
            >
              Sign in
            </Link>
          </Typography>
        )}

        {/* ── Back to all sign-in options (when email form active) ── */}
        {emailFormActive && (
          <Button
            variant="text"
            size="small"
            startIcon={<ArrowBackIcon />}
            onClick={() => {
              setShowEmailForm(false);
              setShowMagicLink(false);
              setMagicLinkSent(false);
              setFormError(null);
            }}
            sx={{
              alignSelf: 'center',
              textTransform: 'none',
              fontFamily: AUTH_FONT_SANS,
              color: t.muted,
            }}
          >
            Back to all sign-in options
          </Button>
        )}
      </Box>
    </Box>
  );
}
