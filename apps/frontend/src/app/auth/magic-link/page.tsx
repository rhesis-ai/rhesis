'use client';

import { useEffect, useState } from 'react';
import { Typography, CircularProgress, Alert, Button } from '@mui/material';
import ErrorOutlineIcon from '@mui/icons-material/ErrorOutline';
import { useSearchParams } from 'next/navigation';
import { signIn } from 'next-auth/react';
import { getBaseUrl } from '@/utils/url-resolver';
import { ONBOARDING_PATH } from '@/constants/paths';
import AuthPageShell from '@/components/auth/AuthPageShell';
import { useAuthStyles } from '@/components/auth/useAuthStyles';
import { RETURN_TO_PARAM, goToReturnTo, withReturnTo } from '@/utils/return-to';
import { rem } from '@/styles/theme-constants';

export default function MagicLinkPage() {
  const { heading, primaryButton } = useAuthStyles();
  const searchParams = useSearchParams();
  const token = searchParams.get('token');
  const returnTo = searchParams.get(RETURN_TO_PARAM);

  const [status, setStatus] = useState<'loading' | 'error'>('loading');
  const [message, setMessage] = useState('Signing you in...');

  useEffect(() => {
    if (!token) {
      setStatus('error');
      setMessage('Invalid or missing magic link token.');
      return;
    }

    const verify = async () => {
      try {
        const response = await fetch(`${getBaseUrl()}/auth/magic-link/verify`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ token }),
        });

        if (!response.ok) {
          const data = await response.json().catch(() => ({}));
          throw new Error(data.detail || 'Magic link verification failed');
        }

        const data = await response.json();

        if (data?.auth_code) {
          const result = await signIn('credentials', {
            code: data.auth_code,
            redirect: false,
          });

          if (result?.error) {
            throw new Error(result.error);
          }

          // With a destination, a new account still passes through onboarding first.
          goToReturnTo(
            returnTo ?? (data.user?.organization_id ? null : ONBOARDING_PATH)
          );
          return;
        }

        throw new Error('No auth code received');
      } catch (err) {
        setStatus('error');
        setMessage(err instanceof Error ? err.message : 'Sign-in failed');
      }
    };

    verify();
  }, [token, returnTo]);

  return (
    <AuthPageShell>
      {status === 'loading' && (
        <>
          <CircularProgress />
          <Typography variant="body1">{message}</Typography>
        </>
      )}

      {status === 'error' && (
        <>
          <ErrorOutlineIcon sx={{ fontSize: rem(48), color: 'error.main' }} />
          <Typography sx={{ ...heading, textAlign: 'center' }}>
            Sign-in failed
          </Typography>
          <Alert severity="error" sx={{ width: '100%' }}>
            {message}
          </Alert>
          <Typography variant="body2" color="text.secondary" align="center">
            The magic link may have expired. Please request a new one.
          </Typography>
          <Button
            variant="contained"
            href={withReturnTo('/', returnTo)}
            fullWidth
            sx={{ ...primaryButton, mt: 1 }}
          >
            Back to sign in
          </Button>
        </>
      )}
    </AuthPageShell>
  );
}
