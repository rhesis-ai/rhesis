'use client';

import { useState } from 'react';
import {
  Box,
  Button,
  Typography,
  CircularProgress,
  useTheme,
} from '@mui/material';
import { alpha } from '@mui/material/styles';
import EmailIcon from '@mui/icons-material/EmailOutlined';
import { useSession } from 'next-auth/react';
import { getBaseUrl } from '@/utils/url-resolver';

export default function VerificationBanner() {
  const theme = useTheme();
  const { data: session } = useSession();
  const [resending, setResending] = useState(false);
  const [resent, setResent] = useState(false);

  const user = session?.user;
  const isEmailVerified = user?.is_email_verified ?? true;

  // Only older accounts, which have no deadline, can be in the app unverified. An account
  // with one is locked out until it verifies, or its instance can't send the email at all.
  if (isEmailVerified || !user?.email || user.email_verification_due_at) {
    return null;
  }

  const handleResend = async () => {
    setResending(true);
    try {
      await fetch(`${getBaseUrl()}/auth/resend-verification`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: user.email }),
      });
      setResent(true);
    } catch {
      // silently fail
    } finally {
      setResending(false);
    }
  };

  const isDark = theme.palette.mode === 'dark';
  const bgGradient = isDark
    ? `linear-gradient(135deg, ${alpha(theme.palette.info.dark, 0.85)} 0%, ${alpha(theme.palette.info.main, 0.7)} 100%)`
    : `linear-gradient(135deg, ${theme.palette.warning.main} 0%, ${theme.palette.warning.light} 100%)`;
  const textColor = isDark
    ? theme.palette.info.contrastText
    : theme.palette.warning.contrastText;

  return (
    <Box
      sx={{
        background: bgGradient,
        py: 0.5,
        px: 2,
        minHeight: theme => theme.spacing(4),
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
      }}
    >
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          gap: 1,
        }}
      >
        <EmailIcon
          sx={{
            fontSize: theme => theme.typography.body2.fontSize,
            color: textColor,
          }}
        />
        <Typography
          variant="caption"
          sx={{
            color: textColor,
            fontWeight: theme => theme.typography.fontWeightMedium,
          }}
        >
          {resent
            ? 'Verification email sent! Check your inbox.'
            : 'Please verify your email address. Check your inbox for a verification link.'}
        </Typography>
        {!resent && (
          <Button
            size="small"
            color="inherit"
            onClick={handleResend}
            disabled={resending}
            startIcon={
              resending ? (
                <CircularProgress size="1em" sx={{ color: textColor }} />
              ) : undefined
            }
            sx={{
              color: textColor,
              fontWeight: theme => theme.typography.fontWeightBold,
              fontSize: theme => theme.typography.caption.fontSize,
              textTransform: 'none',
              minWidth: 'auto',
              py: 0,
              px: 1,
              ml: 0.5,
              borderRadius: theme => `${theme.shape.borderRadius}px`,
              border: `1px solid ${alpha(textColor, 0.5)}`,
              '&:hover': {
                backgroundColor: alpha(textColor, 0.15),
                borderColor: textColor,
              },
              '&.Mui-disabled': {
                color: textColor,
                borderColor: alpha(textColor, 0.5),
                opacity: theme => theme.palette.action.disabledOpacity,
              },
            }}
          >
            Resend
          </Button>
        )}
      </Box>
    </Box>
  );
}
