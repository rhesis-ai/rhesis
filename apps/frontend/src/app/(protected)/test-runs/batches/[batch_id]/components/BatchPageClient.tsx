'use client';

import { useCallback, useState } from 'react';
import { Box, Chip, Link as MuiLink, Typography } from '@mui/material';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import dayjs from 'dayjs';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import RestartAltOutlinedIcon from '@mui/icons-material/RestartAltOutlined';
import AccessDenied from '@/components/common/AccessDenied';
import { useCan } from '@/components/common/Can';
import DetailTabNav from '@/components/common/DetailTabNav';
import { DetailTabPanel } from '@/components/common/DetailTabPanel';
import DocumentTitle from '@/components/common/DocumentTitle';
import { Fab, FabGroup } from '@/components/common/Fab';
import RunAgainDialog from '@/components/common/RunAgainDialog';
import { PageLayout } from '@/components/layout/PageLayout';
import { Capability } from '@/constants/capabilities';
import { testRunBatchKeys, testRunKeys } from '@/constants/query-keys';
import {
  BATCH_REFETCH_MS,
  BATCH_RUNNING_STATUSES,
  BATCH_TAB,
  BATCH_TAB_PARAM,
  BATCH_TIME_FORMAT,
} from '@/constants/test-run-batches';
import { useAccessibilityMode } from '@/hooks/useAccessibilityMode';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { RunAgainRequest } from '@/utils/api-client/interfaces/test-run';
import type { TestRunBatchDetail } from '@/utils/api-client/interfaces/test-run-batch';
import { batchHref, batchTitle } from '@/utils/test-run-batch';
import { detailPageTitle } from '@/utils/document-title';
import BatchConfiguration from './BatchConfiguration';
import BatchRunsTab from './BatchRunsTab';
import BatchSummary from './BatchSummary';
import BatchTitle from './BatchTitle';
import RunStatusChip from './RunStatusChip';
import { BATCH_CRUMBS, BATCH_TABS, batchTabIndex } from './tabs';

interface Props {
  batchId: string;
  initialBatch: TestRunBatchDetail;
}

/** Endpoint, start time and the schedule that started it, on one line. */
function Subtitle({ batch }: { batch: TestRunBatchDetail }) {
  const parts: React.ReactNode[] = [];
  if (batch.endpoint?.name) parts.push(batch.endpoint.name);
  parts.push(`Started ${dayjs(batch.created_at).format(BATCH_TIME_FORMAT)}`);
  if (batch.schedule) {
    parts.push(
      <>
        from schedule{' '}
        <MuiLink
          component={Link}
          href={`/test-runs/schedules/${batch.schedule.id}`}
        >
          {batch.schedule.name ?? 'that started it'}
        </MuiLink>
      </>
    );
  }
  return (
    <Typography
      variant="body2"
      sx={{ color: theme => theme.palette.greyscale.subtitle }}
    >
      {parts.map((part, index) => (
        // Fixed order, never reordered.
        // eslint-disable-next-line react/no-array-index-key
        <Box component="span" key={index}>
          {index > 0 && ' · '}
          {part}
        </Box>
      ))}
    </Typography>
  );
}

export default function BatchPageClient({ batchId, initialBatch }: Props) {
  const canRead = useCan(Capability.TestRun.READ);
  const canExecute = useCan(Capability.TestRun.EXECUTE);
  const router = useRouter();
  const queryClient = useQueryClient();
  const [runAgainOpen, setRunAgainOpen] = useState(false);
  const accessibilityMode = useAccessibilityMode();
  const searchParams = useSearchParams();
  const [tab, setTab] = useState(() =>
    batchTabIndex(searchParams.get(BATCH_TAB_PARAM))
  );

  const { data: batch } = useQuery({
    queryKey: testRunBatchKeys.detail(batchId),
    queryFn: () => new ApiClientFactory().getTestRunsClient().getBatch(batchId),
    initialData: initialBatch,
    refetchOnMount: false,
    // Accessibility mode: nothing updates on its own (WCAG 2.2.2).
    refetchInterval: query =>
      !accessibilityMode &&
      BATCH_RUNNING_STATUSES.includes(query.state.data?.status ?? '')
        ? BATCH_REFETCH_MS
        : false,
    enabled: canRead,
  });

  // Kept in the URL without a server round trip, so a reload or a shared
  // link opens the same tab.
  const changeTab = useCallback((index: number) => {
    setTab(index);
    const params = new URLSearchParams(window.location.search);
    params.set(BATCH_TAB_PARAM, BATCH_TABS[index].key);
    window.history.replaceState(null, '', `?${params.toString()}`);
  }, []);

  const runAgain = useCallback(
    async (request: RunAgainRequest) => {
      const started = await new ApiClientFactory()
        .getTestRunsClient()
        .runBatchAgain(batchId, request);
      void queryClient.invalidateQueries({ queryKey: testRunKeys.all() });
      void queryClient.invalidateQueries({
        queryKey: testRunBatchKeys.all(),
      });
      router.push(batchHref(started.batch_id));
    },
    [batchId, queryClient, router]
  );

  if (!canRead) return <AccessDenied resource="test runs" />;

  const title = batchTitle(batch);
  const running = BATCH_RUNNING_STATUSES.includes(batch.status);
  const tabs = BATCH_TABS.map((t, index) => ({
    ...t,
    label:
      t.key === BATCH_TAB.RUNS ? `${t.label} (${batch.run_count})` : t.label,
    id: `batch-tab-${index}`,
    'aria-controls': `batch-tabpanel-${index}`,
  }));

  const metadata = (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
      <Subtitle batch={batch} />
      <Box
        sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center' }}
      >
        {batch.test_set_tag && (
          <Chip
            size="small"
            variant="outlined"
            label={`Sets tagged ${batch.test_set_tag}`}
          />
        )}
        {batch.tests_tagged.length > 0 && (
          <Chip
            size="small"
            variant="outlined"
            label={`Tests tagged ${batch.tests_tagged.join(', ')}`}
          />
        )}
        <RunStatusChip status={batch.status} />
      </Box>
    </Box>
  );

  return (
    <PageLayout
      title={<BatchTitle batch={batch} title={title} />}
      breadcrumbs={[...BATCH_CRUMBS, { label: title }]}
      metadata={metadata}
      actions={
        canExecute && (
          <FabGroup>
            <Fab
              icon={<RestartAltOutlinedIcon />}
              tooltip={
                running
                  ? 'This batch is still running. It can be run again once it has finished.'
                  : 'Run again'
              }
              onClick={() => setRunAgainOpen(true)}
              disabled={running}
              aria-label="Run again"
            />
          </FabGroup>
        )
      }
    >
      <DocumentTitle title={detailPageTitle(title, 'Test Runs')} />
      <RunAgainDialog
        open={runAgainOpen}
        onClose={() => setRunAgainOpen(false)}
        description="Start a new batch with each run's test set, endpoint and settings. With only failed and errored tests, runs without any are left out."
        usesExperiment={batch.runs.some(run => run.experiment_id)}
        onRunAgain={runAgain}
      />
      <DetailTabNav
        tabs={tabs}
        activeIndex={tab}
        onChange={changeTab}
        aria-label="Test run batch sections"
      />
      <Box>
        {/* Kept mounted so the Compare with choice survives a tab switch. */}
        <DetailTabPanel value={tab} index={0} prefix="batch" keepMounted>
          <BatchSummary batch={batch} />
        </DetailTabPanel>
        <DetailTabPanel value={tab} index={1} prefix="batch">
          <BatchRunsTab runs={batch.runs} />
        </DetailTabPanel>
        <DetailTabPanel value={tab} index={2} prefix="batch">
          <BatchConfiguration batch={batch} />
        </DetailTabPanel>
      </Box>
    </PageLayout>
  );
}
