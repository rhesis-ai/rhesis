'use client';

import {
  Link as MuiLink,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
} from '@mui/material';
import Link from 'next/link';
import dayjs from 'dayjs';
import { SectionCard } from '@/components/common/SectionCard';
import { BATCH_TIME_FORMAT } from '@/constants/test-run-batches';
import type { TestRunBatchRun } from '@/utils/api-client/interfaces/test-run-batch';
import { formatRate, judged, totalsRate } from '@/utils/test-run-batch-compare';
import RunStatusChip from './RunStatusChip';

const time = (iso: string | null) =>
  iso ? dayjs(iso).format(BATCH_TIME_FORMAT) : '—';

/** Every run in the batch, each linking to its own page. */
export default function BatchRunsTab({ runs }: { runs: TestRunBatchRun[] }) {
  return (
    <SectionCard>
      <TableContainer>
        <Table size="small" aria-label="Runs">
          <TableHead>
            <TableRow>
              <TableCell>Name</TableCell>
              <TableCell>Test set</TableCell>
              <TableCell>Version</TableCell>
              <TableCell>Status</TableCell>
              <TableCell>Started</TableCell>
              <TableCell>Completed</TableCell>
              <TableCell align="right">Passed</TableCell>
              <TableCell align="right">Pass rate</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {runs.map(run => (
              <TableRow key={run.id} hover>
                <TableCell>
                  <MuiLink component={Link} href={`/test-runs/${run.id}`}>
                    {run.name || run.id}
                  </MuiLink>
                </TableCell>
                <TableCell>
                  {run.test_set ? (
                    <MuiLink
                      component={Link}
                      href={`/test-sets/${run.test_set.id}`}
                    >
                      {run.test_set.name ?? run.test_set.id}
                    </MuiLink>
                  ) : (
                    '—'
                  )}
                </TableCell>
                <TableCell>{run.version ?? '—'}</TableCell>
                <TableCell>
                  <RunStatusChip status={run.status} />
                </TableCell>
                <TableCell>{time(run.started_at)}</TableCell>
                <TableCell>{time(run.completed_at)}</TableCell>
                <TableCell
                  align="right"
                  sx={{ fontVariantNumeric: 'tabular-nums' }}
                >
                  {run.totals.passed} / {judged(run.totals)}
                </TableCell>
                <TableCell
                  align="right"
                  sx={{ fontVariantNumeric: 'tabular-nums' }}
                >
                  {formatRate(totalsRate(run.totals))}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </SectionCard>
  );
}
