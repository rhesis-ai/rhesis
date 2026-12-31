'use client';

import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Typography,
} from '@mui/material';
import EmailIcon from '@mui/icons-material/EmailOutlined';
import { rem } from '@/styles/theme-constants';
import { useAuthStyles } from './useAuthStyles';

interface CheckEmailPanelProps {
  email: string;
  /** Why the last attempt to continue was refused, if it was. */
  problem: string | null;
  loading: boolean;
  resendState: 'idle' | 'sent' | 'failed';
  onContinue: () => void;
  /** Left out when mail to this address can't be delivered. */
  onResend?: () => void;
  onChangeEmail: () => void;
}

/** Shown after a sign-up whose account stays locked until its email is verified. */
export default function CheckEmailPanel({
  email,
  problem,
  loading,
  resendState,
  onContinue,
  onResend,
  onChangeEmail,
}: CheckEmailPanelProps) {
  const { tokens, heading, subheading, primaryButton } = useAuthStyles();

  return (
    <Box
      sx={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        gap: 2,
        textAlign: 'center',
      }}
    >
      <EmailIcon sx={{ fontSize: rem(44), color: tokens.accent }} />
      <Typography component="h2" sx={heading}>
        Check your email
      </Typography>
      <Typography sx={subheading}>
        We sent a verification link to <strong>{email}</strong>. Open it, then
        come back here to continue.
      </Typography>

      {problem && (
        <Alert severity="warning" sx={{ width: '100%', textAlign: 'left' }}>
          {problem}
        </Alert>
      )}
      {resendState !== 'idle' && (
        <Alert
          severity={resendState === 'sent' ? 'success' : 'error'}
          sx={{ width: '100%', textAlign: 'left' }}
        >
          {resendState === 'sent'
            ? 'We sent a new verification link.'
            : 'Could not send a new link. Please wait a while and try again.'}
        </Alert>
      )}

      <Button
        variant="contained"
        fullWidth
        size="large"
        disabled={loading}
        onClick={onContinue}
        startIcon={
          loading ? <CircularProgress size={20} color="inherit" /> : undefined
        }
        sx={primaryButton}
      >
        I&apos;ve verified my email
      </Button>
      <Box sx={{ display: 'flex', gap: 1 }}>
        {onResend && (
          <Button
            variant="text"
            size="small"
            onClick={onResend}
            sx={{ textTransform: 'none', color: tokens.muted }}
          >
            Send a new link
          </Button>
        )}
        <Button
          variant="text"
          size="small"
          onClick={onChangeEmail}
          sx={{ textTransform: 'none', color: tokens.muted }}
        >
          Use a different email
        </Button>
      </Box>
    </Box>
  );
}
