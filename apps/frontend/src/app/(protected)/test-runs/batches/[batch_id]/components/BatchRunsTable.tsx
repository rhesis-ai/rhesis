'use client';

import { useQueryClient } from '@tanstack/react-query';
import { testRunNameKeys } from '@/constants/query-keys';
import {
  Box,
  Link as MuiLink,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableFooter,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import Link from 'next/link';
import BandChip from '@/app/(protected)/test-runs/[identifier]/components/summary/BandChip';
import type {
  BatchTotals,
  TestRunBatchRun,
} from '@/utils/api-client/interfaces/test-run-batch';
import {
  formatRate,
  judged,
  rateDelta,
  totalsRate,
  type BatchComparison,
} from '@/utils/test-run-batch-compare';
import RateDelta from './RateDelta';
import RunStatusChip from './RunStatusChip';

interface Props {
  comparison: BatchComparison;
  totals: BatchTotals;
  /** Set when comparing: the baseline batch's name and totals. */
  baseline?: { label: string; totals: BatchTotals } | null;
}

const runHref = (runId: string) => `/test-runs/${runId}`;

const setName = (run: TestRunBatchRun) =>
  run.test_set?.name ?? run.name ?? run.id;

function Passed({ totals }: { totals: BatchTotals }) {
  return (
    <>
      {totals.passed} / {judged(totals)}
    </>
  );
}

function Rate({ rate }: { rate: number | null }) {
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
      <Typography
        variant="body2"
        component="span"
        sx={{ fontVariantNumeric: 'tabular-nums' }}
      >
        {formatRate(rate)}
      </Typography>
      <BandChip passRate={rate} />
    </Box>
  );
}

function Muted({ children }: { children: React.ReactNode }) {
  return (
    <Typography variant="body2" component="span" color="text.secondary">
      {children}
    </Typography>
  );
}

/** One row per run in the batch, with the change against the baseline batch. */
export default function BatchRunsTable({
  comparison,
  totals,
  baseline,
}: Props) {
  const queryClient = useQueryClient();
  const { rows, baselineOnly } = comparison;
  const showVersion =
    rows.some(row => row.run.version) ||
    (Boolean(baseline) && baselineOnly.some(run => run.version));
  const comparing = Boolean(baseline);
  const groupRate = totalsRate(totals);
  const groupDelta = baseline
    ? rateDelta(groupRate, totalsRate(baseline.totals))
    : null;

  return (
    <TableContainer>
      <Table size="small" aria-label="Runs in this batch">
        <TableHead>
          <TableRow>
            <TableCell>Test set</TableCell>
            {showVersion && <TableCell>Version</TableCell>}
            <TableCell>Status</TableCell>
            <TableCell align="right">Passed</TableCell>
            <TableCell>Pass rate</TableCell>
            {comparing && <TableCell>vs {baseline?.label}</TableCell>}
            {comparing && <TableCell>Compare</TableCell>}
          </TableRow>
        </TableHead>
        <TableBody>
          {rows.map(({ run, baseline: baselineRun, rate, delta }) => (
            <TableRow key={run.id} hover>
              <TableCell>
                <MuiLink component={Link} href={runHref(run.id)}>
                  {setName(run)}
                </MuiLink>
              </TableCell>
              {showVersion && <TableCell>{run.version ?? '—'}</TableCell>}
              <TableCell>
                <RunStatusChip status={run.status} />
              </TableCell>
              <TableCell
                align="right"
                sx={{ fontVariantNumeric: 'tabular-nums' }}
              >
                <Passed totals={run.totals} />
              </TableCell>
              <TableCell>
                <Rate rate={rate} />
              </TableCell>
              {comparing && (
                <TableCell>
                  {!baselineRun ? (
                    <Muted>Not in the other batch</Muted>
                  ) : delta === null ? (
                    <Muted>—</Muted>
                  ) : (
                    <RateDelta delta={delta} />
                  )}
                </TableCell>
              )}
              {comparing && (
                <TableCell>
                  {baselineRun && (
                    <MuiLink
                      component={Link}
                      href={`${runHref(run.id)}/compare?baseline=${baselineRun.id}`}
                      aria-label={`Compare ${setName(run)} runs`}
                      onClick={() =>
                        queryClient.setQueryData(
                          testRunNameKeys.detail(run.id),
                          run.name
                        )
                      }
                    >
                      Compare runs
                    </MuiLink>
                  )}
                </TableCell>
              )}
            </TableRow>
          ))}
          {comparing &&
            baselineOnly.map(run => (
              <TableRow key={run.id}>
                <TableCell>
                  <MuiLink component={Link} href={runHref(run.id)}>
                    {setName(run)}
                  </MuiLink>
                </TableCell>
                {showVersion && <TableCell>{run.version ?? '—'}</TableCell>}
                <TableCell>
                  <Muted>—</Muted>
                </TableCell>
                <TableCell align="right">
                  <Muted>—</Muted>
                </TableCell>
                <TableCell>
                  <Muted>—</Muted>
                </TableCell>
                <TableCell>
                  <Muted>Not in this batch</Muted>
                </TableCell>
                <TableCell />
              </TableRow>
            ))}
        </TableBody>
        <TableFooter>
          <TableRow>
            <TableCell>
              <Typography variant="body2" fontWeight={600} component="span">
                All runs
              </Typography>
            </TableCell>
            {showVersion && <TableCell />}
            <TableCell />
            <TableCell
              align="right"
              sx={{ fontVariantNumeric: 'tabular-nums' }}
            >
              <Passed totals={totals} />
            </TableCell>
            <TableCell>
              <Rate rate={groupRate} />
            </TableCell>
            {comparing && (
              <TableCell>
                {groupDelta !== null && <RateDelta delta={groupDelta} />}
              </TableCell>
            )}
            {comparing && <TableCell />}
          </TableRow>
        </TableFooter>
      </Table>
    </TableContainer>
  );
}
