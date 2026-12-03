'use client';

import { useMemo, useState } from 'react';
import { Alert, MenuItem, TextField } from '@mui/material';
import { useQuery } from '@tanstack/react-query';
import dayjs from 'dayjs';
import { SectionCard } from '@/components/common/SectionCard';
import { testRunBatchKeys } from '@/constants/query-keys';
import {
  BATCH_COMPARE_LIMIT,
  BATCH_TIME_FORMAT,
} from '@/constants/test-run-batches';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type {
  TestRunBatchDetail,
  TestRunBatchListParams,
  TestRunBatchSummary,
} from '@/utils/api-client/interfaces/test-run-batch';
import {
  formatRate,
  pairRuns,
  totalsRate,
} from '@/utils/test-run-batch-compare';
import BatchKpis from './BatchKpis';
import BatchProgress from './BatchProgress';
import BatchRunsTable from './BatchRunsTable';

const NONE = '';

/** Earlier batches worth comparing with. A tag or a schedule names the series
 * outright; otherwise the sets it ran do, since the comparison pairs runs by
 * test set either way. */
function compareScope(
  batch: TestRunBatchDetail
): TestRunBatchListParams | null {
  if (batch.test_set_tag) return { test_set_tag: batch.test_set_tag };
  if (batch.schedule) return { schedule_id: batch.schedule.id };
  const testSetIds = [
    ...new Set(
      batch.runs.map(run => run.test_set?.id).filter((id): id is string => !!id)
    ),
  ];
  return testSetIds.length > 0 ? { test_set_ids: testSetIds } : null;
}

const startedLabel = (batch: TestRunBatchSummary) =>
  dayjs(batch.created_at).format(BATCH_TIME_FORMAT);

function optionLabel(batch: TestRunBatchSummary) {
  const rate = totalsRate(batch.totals);
  return `${startedLabel(batch)} · ${rate === null ? 'no results' : formatRate(rate)}`;
}

/** The batch's numbers and its runs, optionally against an earlier batch. */
export default function BatchSummary({ batch }: { batch: TestRunBatchDetail }) {
  const [baselineId, setBaselineId] = useState<string>(
    batch.previous_batch_id ?? NONE
  );
  const scope = compareScope(batch);

  const earlier = useQuery({
    queryKey: testRunBatchKeys.earlier(
      scope?.test_set_tag ?? null,
      scope?.schedule_id ?? null,
      batch.created_at,
      scope?.test_set_ids ?? null
    ),
    queryFn: () =>
      new ApiClientFactory().getTestRunsClient().listBatches({
        ...(scope ?? {}),
        before: batch.created_at,
        limit: BATCH_COMPARE_LIMIT,
      }),
    enabled: scope !== null,
  });

  const baselineQuery = useQuery({
    queryKey: testRunBatchKeys.detail(baselineId),
    queryFn: () =>
      new ApiClientFactory().getTestRunsClient().getBatch(baselineId),
    enabled: baselineId !== NONE,
  });
  const baseline = baselineId !== NONE ? baselineQuery.data : undefined;

  const options = useMemo(() => {
    const list = [...(earlier.data ?? [])];
    // The chosen batch may be older than the list reaches.
    if (baseline && !list.some(o => o.batch_id === baseline.batch_id)) {
      list.push(baseline);
    }
    return list;
  }, [earlier.data, baseline]);

  const comparison = useMemo(
    () => pairRuns(batch.runs, baseline?.runs ?? null),
    [batch.runs, baseline]
  );
  const baselineLabel = baseline ? startedLabel(baseline) : '';
  const selectable = options.some(o => o.batch_id === baselineId);

  const skipped = batch.skipped ?? [];

  return (
    <>
      {skipped.length > 0 && (
        <Alert severity="info" sx={{ mb: 2 }}>
          {skipped.length === 1
            ? `${skipped[0].test_set} was left out: it had nothing to run.`
            : `${skipped.length} test sets were left out, with nothing to run: ${skipped
                .map(s => s.test_set)
                .join(', ')}.`}
        </Alert>
      )}
      <BatchKpis
        batch={batch}
        baseline={baseline ? { batch: baseline, label: baselineLabel } : null}
      />
      <BatchProgress batch={batch} />
      <SectionCard
        title="Runs in this batch"
        subtitle="Each test set ran once. Open a run to see its results, traces and annotations."
        actions={
          // A tag's first batch has nothing before it, so the control would
          // open on "None" alone.
          scope &&
          (options.length > 0 || baselineId !== NONE) && (
            <TextField
              select
              size="small"
              label="Compare with"
              value={selectable ? baselineId : NONE}
              onChange={event => setBaselineId(event.target.value)}
              sx={{ minWidth: theme => theme.spacing(32) }}
            >
              <MenuItem value={NONE}>None</MenuItem>
              {options.map(option => (
                <MenuItem key={option.batch_id} value={option.batch_id}>
                  {optionLabel(option)}
                </MenuItem>
              ))}
            </TextField>
          )
        }
      >
        {baselineQuery.isError && baselineId !== NONE && (
          <Alert severity="warning" sx={{ mb: 2 }}>
            Could not load the batch to compare with.
          </Alert>
        )}
        <BatchRunsTable
          comparison={comparison}
          totals={batch.totals}
          baseline={
            baseline ? { label: baselineLabel, totals: baseline.totals } : null
          }
        />
      </SectionCard>
    </>
  );
}
