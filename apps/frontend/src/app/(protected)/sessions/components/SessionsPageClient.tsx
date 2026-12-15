'use client';

import * as React from 'react';
import Link from 'next/link';
import { useSession } from 'next-auth/react';
import { useQuery } from '@tanstack/react-query';
import {
  Alert,
  Chip,
  Link as MuiLink,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
} from '@mui/material';
import { PageLayout } from '@/components/layout/PageLayout';
import { SectionCard } from '@/components/common/SectionCard';
import SectionEmptyState from '@/components/common/SectionEmptyState';
import AccessDenied from '@/components/common/AccessDenied';
import PageLoadingState from '@/components/common/PageLoadingState';
import { useCanWithStatus } from '@/components/common/Can';
import { TerminalIcon } from '@/components/icons';
import { Capability } from '@/constants/capabilities';
import { devSessionKeys } from '@/constants/query-keys';
import { PAGE_HEADERS } from '@/constants/page-headers';
import {
  SESSION_STATUS_COLOR,
  SESSION_STATUS_LABEL,
  sessionHref,
} from '@/constants/dev-sessions';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
import { formatDate } from '@/utils/date';
import { formatMoney } from '@/utils/money';

/** The project's sessions, newest first. */
export default function SessionsPageClient() {
  const { status } = useSession();
  const { allowed: canRead, loading: permsLoading } = useCanWithStatus(
    Capability.DevSession.READ
  );
  const { data, error, isLoading } = useQuery({
    queryKey: devSessionKeys.list(),
    enabled: isAuthenticated(status) && canRead,
    queryFn: () => new ApiClientFactory().getDevSessionsClient().list(),
  });

  if (permsLoading) return <PageLoadingState />;
  if (!canRead) return <AccessDenied resource="sessions" />;

  const header = PAGE_HEADERS.sessions;
  return (
    <PageLayout title={header.title} description={header.description}>
      {error && <Alert severity="error">Could not load the sessions.</Alert>}
      {isLoading && <PageLoadingState />}
      {data && data.length === 0 && (
        <SectionCard>
          <SectionEmptyState
            icon={TerminalIcon}
            title="No sessions yet"
            description="Ask your coding agent to test or fix your agent with Rhesis. Each request becomes a session here."
            inset={false}
          />
        </SectionCard>
      )}
      {data && data.length > 0 && (
        <SectionCard>
          <TableContainer>
            <Table size="small" aria-label="Sessions">
              <TableHead>
                <TableRow>
                  <TableCell>Request</TableCell>
                  <TableCell>Status</TableCell>
                  <TableCell>Started</TableCell>
                  <TableCell>Budget</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {data.map(session => (
                  <TableRow key={session.id}>
                    <TableCell>
                      <MuiLink component={Link} href={sessionHref(session.id)}>
                        {session.title}
                      </MuiLink>
                    </TableCell>
                    <TableCell>
                      <Chip
                        size="small"
                        label={
                          SESSION_STATUS_LABEL[session.status] ?? session.status
                        }
                        color={
                          SESSION_STATUS_COLOR[session.status] ?? 'default'
                        }
                      />
                    </TableCell>
                    <TableCell>{formatDate(session.created_at)}</TableCell>
                    <TableCell>
                      {session.budget_usd === null
                        ? 'Not set'
                        : formatMoney(session.budget_usd)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        </SectionCard>
      )}
    </PageLayout>
  );
}
