'use client';

import * as React from 'react';
import {
  Box,
  Chip,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import { SectionCard } from '@/components/common/SectionCard';
import SectionEmptyState from '@/components/common/SectionEmptyState';
import CompareArrowsIcon from '@mui/icons-material/CompareArrows';
import {
  BASELINE_KIND_LABEL,
  COMPARISON_VERDICT_COLOR,
  COMPARISON_VERDICT_LABEL,
} from '@/constants/dev-sessions';
import type {
  SessionComparison,
  SessionRun,
} from '@/utils/api-client/interfaces/dev-session';
import {
  metricSentence,
  percent,
  plural,
} from '../../components/session-format';
import NoiseBand from './NoiseBand';
import SampleRow, { type TraceRef } from './SampleRow';

function runNumber(runs: SessionRun[], id: string): string {
  const index = runs.findIndex(run => run.run.id === id);
  return index >= 0 ? `run ${index + 1}` : 'a run outside this session';
}

function ComparisonCard({
  comparison,
  runs,
  selected,
  onOpenTrace,
}: {
  comparison: SessionComparison;
  runs: SessionRun[];
  selected: boolean;
  onOpenTrace: (trace: TraceRef) => void;
}) {
  const ref = React.useRef<HTMLDivElement>(null);
  React.useEffect(() => {
    if (selected) ref.current?.scrollIntoView?.({ block: 'start' });
  }, [selected]);
  const { result } = comparison;
  const after = runNumber(runs, comparison.test_run_id);
  const before = runNumber(runs, comparison.baseline_run_id);
  const toFail = result.flipped?.to_fail ?? [];
  const toPass = result.flipped?.to_pass ?? 0;

  return (
    <Box ref={ref} id={`comparison-${comparison.id}`}>
      <SectionCard
        title={`${after[0].toUpperCase()}${after.slice(1)} against ${before}`}
        subtitle={`Compared with ${BASELINE_KIND_LABEL[comparison.baseline_kind] ?? comparison.baseline_kind}, over ${plural(result.tests_matched ?? 0, 'conversation', 'conversations')} both runs played.`}
        actions={
          <Chip
            label={
              COMPARISON_VERDICT_LABEL[comparison.verdict] ?? comparison.verdict
            }
            color={COMPARISON_VERDICT_COLOR[comparison.verdict] ?? 'default'}
          />
        }
      >
        <Stack spacing={2}>
          <Table size="small" aria-label="Each check before and after">
            <TableHead>
              <TableRow>
                <TableCell>Check</TableCell>
                <TableCell>Before</TableCell>
                <TableCell>After</TableCell>
                <TableCell>Change against noise</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {result.metrics.map(metric => (
                <TableRow key={metric.name} sx={{ verticalAlign: 'top' }}>
                  <TableCell>
                    <Typography variant="body2">{metric.name}</Typography>
                    <Typography variant="caption" color="text.secondary">
                      {COMPARISON_VERDICT_LABEL[metric.verdict] ??
                        metric.verdict}
                    </Typography>
                  </TableCell>
                  <TableCell>{percent(metric.before)}</TableCell>
                  <TableCell>{percent(metric.after)}</TableCell>
                  <TableCell>
                    <NoiseBand metric={metric} />
                    <Typography variant="caption" color="text.secondary">
                      {metricSentence(metric)}
                    </Typography>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>

          {(result.effects ?? []).map(effect => (
            <Typography key={effect.metric} variant="body2">
              {effect.metric} failed {effect.failing_before} times before the
              change and {effect.failing_after} times after.
            </Typography>
          ))}

          {toPass > 0 && (
            <Typography variant="body2">
              {plural(
                toPass,
                'conversation now passes',
                'conversations now pass'
              )}{' '}
              that failed before.
            </Typography>
          )}
          {toFail.length > 0 && (
            <Box>
              <Typography variant="subtitle2" component="p" sx={{ mb: 0.5 }}>
                Conversations that now fail
              </Typography>
              <Stack spacing={0.5}>
                {toFail.map(test => (
                  <SampleRow
                    key={`${test.test}-${test.trace_id}`}
                    text={`${test.test} (passed ${test.before} before, ${test.after} after)`}
                    action="Show the failing step"
                    trace={test}
                    onOpenTrace={onOpenTrace}
                  />
                ))}
              </Stack>
            </Box>
          )}

          {result.cost_usd_per_conversation && (
            <Typography variant="body2">
              The agent&apos;s own model cost per conversation went from{' '}
              {result.cost_usd_per_conversation.before} to{' '}
              {result.cost_usd_per_conversation.after} USD (
              {COMPARISON_VERDICT_LABEL[
                result.cost_usd_per_conversation.verdict
              ] ?? result.cost_usd_per_conversation.verdict}
              ).
            </Typography>
          )}
          {result.seconds_per_conversation && (
            <Typography variant="body2">
              A conversation took {result.seconds_per_conversation.before} s
              before and {result.seconds_per_conversation.after} s after. Time
              moves with how busy the machine is, so it gets no verdict.
            </Typography>
          )}
          {result.runs_needed && (
            <Typography variant="body2">{result.runs_needed}</Typography>
          )}
          {result.method && (
            <Typography variant="caption" color="text.secondary">
              {result.method}
            </Typography>
          )}
        </Stack>
      </SectionCard>
    </Box>
  );
}

/** Each comparison: did the change help, against the noise of unchanged code. */
export default function SessionComparisonsTab({
  comparisons,
  runs,
  selectedId,
  onOpenTrace,
}: {
  comparisons: SessionComparison[];
  runs: SessionRun[];
  selectedId: string | null;
  onOpenTrace: (trace: TraceRef) => void;
}) {
  if (comparisons.length === 0) {
    return (
      <SectionCard>
        <SectionEmptyState
          icon={CompareArrowsIcon}
          title="No comparisons yet"
          description="After it changes the code and runs again, the coding agent compares the two runs here and says whether the change beat the noise."
          inset={false}
        />
      </SectionCard>
    );
  }
  return (
    <>
      {[...comparisons].reverse().map(comparison => (
        <ComparisonCard
          key={comparison.id}
          comparison={comparison}
          runs={runs}
          selected={comparison.id === selectedId}
          onOpenTrace={onOpenTrace}
        />
      ))}
    </>
  );
}
