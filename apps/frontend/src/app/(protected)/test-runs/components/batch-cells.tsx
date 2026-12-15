'use client';

import type { ReactNode } from 'react';
import Box from '@mui/material/Box';
import Chip from '@mui/material/Chip';
import Tooltip from '@mui/material/Tooltip';
import Typography from '@mui/material/Typography';
import type {
  BatchExperimentRef,
  TestRunBatchSummary,
} from '@/utils/api-client/interfaces/test-run-batch';

/** Inline chip sized to sit inside a grid row without changing its height. */
export const compactChipSx = {
  height: 20,
  '& .MuiChip-label': { px: 0.75 },
} as const;

/** What a batch's sets have in common as a type, "Mixed" when they differ. */
export const MIXED_TYPE_LABEL = 'Mixed';

export function batchSetNames(batch: TestRunBatchSummary): string[] {
  return batch.test_sets.map(set => set.name ?? '').filter(Boolean);
}

export function batchSetType(batch: TestRunBatchSummary): string | null {
  const types = new Set(batch.test_sets.map(set => set.type).filter(Boolean));
  if (types.size === 0) return null;
  return types.size === 1 ? String([...types][0]) : MIXED_TYPE_LABEL;
}

export function experimentLabel(experiment: BatchExperimentRef): string {
  return [experiment.name, experiment.version].filter(Boolean).join(' ');
}

/** One name, then "+N"; every name, and the tag that picked them, on hover. */
function FirstAndMore({
  first,
  rest,
  title,
}: {
  first: string;
  rest: number;
  title: ReactNode;
}) {
  return (
    <Tooltip title={title}>
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          gap: 0.5,
          height: '100%',
          minWidth: 0,
        }}
      >
        <Typography variant="body2" noWrap>
          {first}
        </Typography>
        {rest > 0 && (
          <Chip
            label={`+${rest}`}
            size="small"
            variant="outlined"
            sx={{ ...compactChipSx, flexShrink: 0 }}
          />
        )}
      </Box>
    </Tooltip>
  );
}

function Lines({ heading, lines }: { heading?: string; lines: string[] }) {
  return (
    <Box>
      {heading && (
        <Typography variant="caption" component="div" sx={{ mb: 0.5 }}>
          {heading}
        </Typography>
      )}
      {lines.map(line => (
        <Typography key={line} variant="caption" component="div">
          {line}
        </Typography>
      ))}
    </Box>
  );
}

export function BatchTestSetsCell({ batch }: { batch: TestRunBatchSummary }) {
  const names = batchSetNames(batch);
  if (names.length === 0) return null;
  return (
    <FirstAndMore
      first={names[0]}
      rest={names.length - 1}
      title={
        <Lines
          heading={
            batch.test_set_tag ? `Sets tagged ${batch.test_set_tag}` : undefined
          }
          lines={names}
        />
      }
    />
  );
}

export function BatchExperimentsCell({
  batch,
}: {
  batch: TestRunBatchSummary;
}) {
  const labels = (batch.experiments ?? []).map(experimentLabel);
  if (labels.length === 0) return null;
  return (
    <FirstAndMore
      first={labels[0]}
      rest={labels.length - 1}
      title={<Lines lines={labels} />}
    />
  );
}
