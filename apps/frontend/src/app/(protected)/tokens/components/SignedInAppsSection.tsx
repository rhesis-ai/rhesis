'use client';

import * as React from 'react';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { DeleteModal } from '@/components/common/DeleteModal';
import VisuallyHidden from '@/components/common/VisuallyHidden';
import { useNotifications } from '@/components/common/NotificationContext';
import { OAUTH_SCOPE_LABELS, isOAuthScope } from '@/constants/oauth';
import { oauthGrantKeys } from '@/constants/query-keys';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { OAuthGrant } from '@/utils/api-client/interfaces/oauth';
import { formatDate } from '@/utils/date';
import { getApiErrorMessage } from '@/utils/error-utils';
import { PAGE_SECTION_GAP } from '@/styles/theme-constants';

const HEADING_ID = 'signed-in-apps-heading';

function scopeLabel(scope: string): string {
  return scope
    .split(/\s+/)
    .filter(Boolean)
    .map(s => (isOAuthScope(s) ? OAUTH_SCOPE_LABELS[s] : s))
    .join(', ');
}

function fetchGrants(): Promise<OAuthGrant[]> {
  return new ApiClientFactory().getOAuthClient().listGrants();
}

/**
 * Apps the user signed in to with their account (OAuth grants), such as the
 * command line. Signing one out stops it using the account right away.
 */
export default function SignedInAppsSection() {
  const queryClient = useQueryClient();
  const { show } = useNotifications();
  const [toRevoke, setToRevoke] = React.useState<OAuthGrant | null>(null);
  const [revoking, setRevoking] = React.useState(false);

  const grants = useQuery({
    queryKey: oauthGrantKeys.all(),
    queryFn: fetchGrants,
  });

  const revoke = async () => {
    if (!toRevoke) return;
    setRevoking(true);
    try {
      await new ApiClientFactory().getOAuthClient().revokeGrant(toRevoke.id);
      show(`Signed out ${toRevoke.client_name}.`, { severity: 'success' });
      setToRevoke(null);
      await queryClient.invalidateQueries({ queryKey: oauthGrantKeys.all() });
    } catch (error) {
      show(getApiErrorMessage(error, 'Could not sign out this app.'), {
        severity: 'error',
      });
    } finally {
      setRevoking(false);
    }
  };

  let content: React.ReactNode;
  if (grants.isPending) {
    content = (
      <Box role="status" sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
        <CircularProgress size="1.25em" aria-hidden />
        <Typography color="text.secondary">
          Loading signed-in apps...
        </Typography>
      </Box>
    );
  } else if (grants.isError) {
    content = (
      <Alert severity="error">
        {getApiErrorMessage(grants.error, 'Could not load signed-in apps.')}
      </Alert>
    );
  } else if (grants.data.length === 0) {
    content = (
      <Typography color="text.secondary">
        No apps are signed in with your account. When you sign in to an app,
        such as the Rhesis command line, it shows up here.
      </Typography>
    );
  } else {
    content = (
      <TableContainer>
        <Table size="small" aria-labelledby={HEADING_ID}>
          <TableHead>
            <TableRow>
              <TableCell>App</TableCell>
              <TableCell>Access</TableCell>
              <TableCell>Signed in</TableCell>
              <TableCell>Last used</TableCell>
              <TableCell>
                <VisuallyHidden component="span">Actions</VisuallyHidden>
              </TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {grants.data.map(grant => (
              <TableRow key={grant.id}>
                <TableCell>{grant.client_name}</TableCell>
                <TableCell>{scopeLabel(grant.scope)}</TableCell>
                <TableCell>{formatDate(grant.created_at)}</TableCell>
                <TableCell>
                  {grant.last_used_at
                    ? formatDate(grant.last_used_at)
                    : 'Never'}
                </TableCell>
                <TableCell align="right">
                  <Button
                    size="small"
                    color="error"
                    onClick={() => setToRevoke(grant)}
                    aria-label={`Sign out ${grant.client_name}`}
                  >
                    Sign out
                  </Button>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    );
  }

  return (
    <Box
      component="section"
      aria-labelledby={HEADING_ID}
      sx={{ mt: PAGE_SECTION_GAP }}
    >
      <Typography variant="h6" component="h2" id={HEADING_ID}>
        Signed-in apps
      </Typography>
      <Typography color="text.secondary" sx={{ mb: 2 }}>
        Apps you signed in to with your account. Sign one out to stop it using
        your account.
      </Typography>
      {content}

      <DeleteModal
        open={toRevoke !== null}
        onClose={() => setToRevoke(null)}
        onConfirm={revoke}
        isLoading={revoking}
        title={`Sign out ${toRevoke?.client_name ?? 'this app'}?`}
        message={`${toRevoke?.client_name ?? 'This app'} loses access to your account right away. You can sign in to it again later.`}
        confirmButtonText={revoking ? 'Signing out...' : 'Sign out'}
      />
    </Box>
  );
}
