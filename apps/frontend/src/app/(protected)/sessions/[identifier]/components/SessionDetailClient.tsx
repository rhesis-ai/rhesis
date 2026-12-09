'use client';

import * as React from 'react';
import { useSearchParams } from 'next/navigation';
import { useSession } from 'next-auth/react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Alert, Button, Stack } from '@mui/material';
import { PageLayout } from '@/components/layout/PageLayout';
import DetailMetadataStrip from '@/components/common/DetailMetadataStrip';
import DetailTabNav from '@/components/common/DetailTabNav';
import { DetailTabPanel } from '@/components/common/DetailTabPanel';
import { DeleteModal } from '@/components/common/DeleteModal';
import AccessDenied from '@/components/common/AccessDenied';
import PageLoadingState from '@/components/common/PageLoadingState';
import { can, useCanWithStatus } from '@/components/common/Can';
import { useNotifications } from '@/components/common/NotificationContext';
import { Capability } from '@/constants/capabilities';
import { devSessionKeys } from '@/constants/query-keys';
import { PAGE_HEADERS, directoryCrumb } from '@/constants/page-headers';
import {
  APPROVAL_MODE_LABEL,
  RUN_LIVE_STATUSES,
  SESSION_PARAM,
  SESSION_REFETCH_MS,
  SESSION_STATUS,
  SESSION_STATUS_LABEL,
  SESSION_TAB,
  SESSION_TABS,
  type SessionTab,
} from '@/constants/dev-sessions';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { DevSessionPage } from '@/utils/api-client/interfaces/dev-session';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { detailPageTitle } from '@/utils/document-title';
import { formatDate } from '@/utils/date';
import { budgetText, counted, usd } from '../../components/session-format';
import SessionPlanTab from './SessionPlanTab';
import SessionRunsTab from './SessionRunsTab';
import SessionFailuresTab from './SessionFailuresTab';
import SessionComparisonsTab from './SessionComparisonsTab';
import SessionChangesTab from './SessionChangesTab';
import SessionItemsTab from './SessionItemsTab';

const TAB_PREFIX = 'session';

function tabCounts(page: DevSessionPage): Record<SessionTab, number> {
  const latest = [...page.runs].reverse().find(run => run.failures);
  return {
    [SESSION_TAB.PLAN]: 0,
    [SESSION_TAB.RUNS]: page.runs.length,
    [SESSION_TAB.FAILURES]: latest?.failure_groups ?? 0,
    [SESSION_TAB.COMPARISONS]: page.comparisons.length,
    [SESSION_TAB.CHANGES]: page.changes.length,
    [SESSION_TAB.ITEMS]: page.items.reduce(
      (sum, group) => sum + group.count,
      0
    ),
  };
}

function initialTab(params: URLSearchParams): number {
  const key = params.get(SESSION_PARAM.COMPARISON)
    ? SESSION_TAB.COMPARISONS
    : params.get(SESSION_PARAM.RUN)
      ? SESSION_TAB.RUNS
      : SESSION_TAB.PLAN;
  return SESSION_TABS.findIndex(tab => tab.key === key);
}

export default function SessionDetailClient({
  sessionId,
  initialPage,
}: {
  sessionId: string;
  initialPage: DevSessionPage;
}) {
  const { status } = useSession();
  const params = useSearchParams();
  const notifications = useNotifications();
  const queryClient = useQueryClient();
  const { allowed: canRead, loading: permsLoading } = useCanWithStatus(
    Capability.DevSession.READ
  );
  const [activeTab, setActiveTab] = React.useState(() => initialTab(params));
  const [confirmDiscard, setConfirmDiscard] = React.useState(false);
  const [saving, setSaving] = React.useState(false);
  // The run "What went wrong" opens on: the linked run, until one is picked.
  const [failuresRun, setFailuresRun] = React.useState(() =>
    params.get(SESSION_PARAM.RUN)
  );

  const { data: page } = useQuery<DevSessionPage>({
    queryKey: devSessionKeys.detail(sessionId),
    initialData: initialPage,
    enabled: isAuthenticated(status) && canRead,
    queryFn: () =>
      new ApiClientFactory().getDevSessionsClient().getPage(sessionId),
    refetchInterval: query =>
      query.state.data?.runs.some(run => RUN_LIVE_STATUSES.has(run.run.status))
        ? SESSION_REFETCH_MS
        : false,
  });

  useDocumentTitle(detailPageTitle(page.title, PAGE_HEADERS.sessions.title));

  const approve = async () => {
    setSaving(true);
    try {
      await new ApiClientFactory().getDevSessionsClient().approve(sessionId);
      await queryClient.invalidateQueries({
        queryKey: devSessionKeys.detail(sessionId),
      });
      notifications.show('Approved. The coding agent can run now.', {
        severity: 'success',
      });
    } catch (error) {
      notifications.show(
        error instanceof Error ? error.message : 'Could not approve the plan',
        { severity: 'error' }
      );
    } finally {
      setSaving(false);
    }
  };

  const setSessionStatus = async (next: string) => {
    setSaving(true);
    try {
      await new ApiClientFactory()
        .getDevSessionsClient()
        .setStatus(sessionId, next);
      await queryClient.invalidateQueries({
        queryKey: devSessionKeys.detail(sessionId),
      });
      notifications.show(
        next === SESSION_STATUS.KEPT
          ? 'Session kept'
          : 'Session discarded. What it made is in the recycle bin.',
        { severity: 'success' }
      );
    } catch (error) {
      notifications.show(
        error instanceof Error ? error.message : 'Could not change the session',
        { severity: 'error' }
      );
    } finally {
      setSaving(false);
      setConfirmDiscard(false);
    }
  };

  if (permsLoading) return <PageLoadingState />;
  if (!canRead) return <AccessDenied resource="sessions" />;

  const counts = tabCounts(page);
  const canUpdate = can(page, Capability.DevSession.UPDATE);
  const selectedRun = params.get(SESSION_PARAM.RUN);
  const selectedComparison = params.get(SESSION_PARAM.COMPARISON);

  const metadata = [
    {
      label: 'Status',
      value: SESSION_STATUS_LABEL[page.status] ?? page.status,
    },
    { label: 'Repository', value: page.repo.name },
    { label: 'Project', value: page.project.name },
    { label: 'Started', value: formatDate(page.created_at) },
    {
      label: 'Spent',
      value: budgetText(
        page.spent_usd,
        page.budget_usd,
        page.runs.some(run => run.verdict !== undefined)
      ),
    },
    {
      label: 'Asks you',
      value: APPROVAL_MODE_LABEL[page.approval_mode] ?? page.approval_mode,
    },
  ];

  const actions = canUpdate && page.status !== SESSION_STATUS.DISCARDED && (
    <Stack direction="row" spacing={1}>
      {page.status === SESSION_STATUS.ACTIVE && (
        <Button
          variant="contained"
          disabled={saving}
          onClick={() => void setSessionStatus(SESSION_STATUS.KEPT)}
        >
          Keep
        </Button>
      )}
      <Button
        variant="outlined"
        color="error"
        disabled={saving}
        onClick={() => setConfirmDiscard(true)}
      >
        Discard
      </Button>
    </Stack>
  );

  return (
    <PageLayout
      title={page.title}
      description={page.request === page.title ? undefined : page.request}
      breadcrumbs={[
        directoryCrumb(PAGE_HEADERS.sessions),
        { label: page.title },
      ]}
      metadata={<DetailMetadataStrip items={metadata} />}
      actions={actions || undefined}
    >
      <Stack spacing={2} sx={{ mb: 3, '&:empty': { display: 'none' } }}>
        {page.budget_stop && (
          <Alert severity="warning">
            The coding agent stopped before a run that needed{' '}
            {usd(page.budget_stop.needed_usd)}, with{' '}
            {usd(page.budget_stop.left_usd)} of the budget left. Raise the
            budget to let it go on.
          </Alert>
        )}
        {page.status === SESSION_STATUS.DISCARDED && (
          <Alert severity="info">
            This session was discarded. What it made is in the recycle bin,
            where you can restore it.
          </Alert>
        )}
      </Stack>

      <DetailTabNav
        tabs={SESSION_TABS.map(({ key, label, counted: hasCount }, index) => ({
          key,
          label: hasCount ? counted(label, counts[key]) : label,
          id: `${TAB_PREFIX}-tab-${index}`,
          'aria-controls': `${TAB_PREFIX}-tabpanel-${index}`,
        }))}
        activeIndex={activeTab}
        onChange={setActiveTab}
        aria-label="Session sections"
        scrollable
      />

      <DetailTabPanel value={activeTab} index={0} prefix={TAB_PREFIX}>
        <SessionPlanTab
          page={page}
          approving={saving}
          focusApprove={params.get(SESSION_PARAM.APPROVE) !== null}
          onApprove={() => void approve()}
        />
      </DetailTabPanel>
      <DetailTabPanel value={activeTab} index={1} prefix={TAB_PREFIX}>
        <SessionRunsTab
          runs={page.runs}
          selectedRunId={selectedRun}
          onShowFailures={runId => {
            setFailuresRun(runId);
            setActiveTab(
              SESSION_TABS.findIndex(tab => tab.key === SESSION_TAB.FAILURES)
            );
          }}
        />
      </DetailTabPanel>
      <DetailTabPanel value={activeTab} index={2} prefix={TAB_PREFIX}>
        <SessionFailuresTab
          key={failuresRun ?? ''}
          runs={page.runs}
          projectId={page.project.id}
          initialRunId={failuresRun}
        />
      </DetailTabPanel>
      <DetailTabPanel value={activeTab} index={3} prefix={TAB_PREFIX}>
        <SessionComparisonsTab
          comparisons={page.comparisons}
          runs={page.runs}
          projectId={page.project.id}
          selectedId={selectedComparison}
        />
      </DetailTabPanel>
      <DetailTabPanel value={activeTab} index={4} prefix={TAB_PREFIX}>
        <SessionChangesTab changes={page.changes} repoUrl={page.repo.web_url} />
      </DetailTabPanel>
      <DetailTabPanel value={activeTab} index={5} prefix={TAB_PREFIX}>
        <SessionItemsTab items={page.items} status={page.status} />
      </DetailTabPanel>

      <DeleteModal
        open={confirmDiscard}
        onClose={() => setConfirmDiscard(false)}
        onConfirm={() => void setSessionStatus(SESSION_STATUS.DISCARDED)}
        isLoading={saving}
        title="Discard this session?"
        message="Everything the coding agent made in this session goes to the recycle bin: its checks, conversations and runs. What it only used, such as your agent's connection, stays."
        confirmButtonText="Discard"
      />
    </PageLayout>
  );
}
