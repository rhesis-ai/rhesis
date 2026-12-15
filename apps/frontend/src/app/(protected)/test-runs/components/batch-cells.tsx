'use client';

import Box from '@mui/material/Box';
import Chip from '@mui/material/Chip';
import Tooltip from '@mui/material/Tooltip';
import Typography from '@mui/material/Typography';
import GridBadge from '@/components/common/GridBadge';
import type {
  BatchExperimentRef,
  TestRunBatchSummary,
} from '@/utils/api-client/interfaces/test-run-batch';

/** Inline chip sized to sit inside a grid row without changing its height. */
export const compactChipSx = {
  height: 20,
  '& .MuiChip-label': { px: 0.75 },
} as const;

export function batchSetNames(batch: TestRunBatchSummary): string[] {
  return batch.test_sets.map(set => set.name ?? '').filter(Boolean);
}

/** The types of a batch's sets, each once, in run order. */
export function batchSetTypes(batch: TestRunBatchSummary): string[] {
  const types = batch.test_sets.map(set => set.type ?? '').filter(Boolean);
  return [...new Set(types)];
}

export function experimentLabel(experiment: BatchExperimentRef): string {
  return [experiment.name, experiment.version].filter(Boolean).join(' ');
}

/** The first item, then "+N"; every item, under an optional heading, on hover. */
function FirstAndMore({
  items,
  heading,
  badge = false,
}: {
  items: string[];
  heading?: string;
  /** Show the first item as a badge, as the Type column does. */
  badge?: boolean;
}) {
  if (items.length === 0) return null;
  return (
    <Tooltip
      title={
        <Box>
          {heading && (
            <Typography variant="caption" component="div" sx={{ mb: 0.5 }}>
              {heading}
            </Typography>
          )}
          {items.map(item => (
            <Typography key={item} variant="caption" component="div">
              {item}
            </Typography>
          ))}
        </Box>
      }
    >
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          gap: 0.5,
          height: '100%',
          minWidth: 0,
        }}
      >
        {badge ? (
          <GridBadge label={items[0]} />
        ) : (
          <Typography variant="body2" noWrap>
            {items[0]}
          </Typography>
        )}
        {items.length > 1 && (
          <Chip
            label={`+${items.length - 1}`}
            size="small"
            variant="outlined"
            sx={{ ...compactChipSx, flexShrink: 0 }}
          />
        )}
      </Box>
    </Tooltip>
  );
}

export function BatchTestSetsCell({ batch }: { batch: TestRunBatchSummary }) {
  return (
    <FirstAndMore
      items={batchSetNames(batch)}
      heading={
        batch.test_set_tag ? `Sets tagged ${batch.test_set_tag}` : undefined
      }
    />
  );
}

export function BatchExperimentsCell({
  batch,
}: {
  batch: TestRunBatchSummary;
}) {
  return (
    <FirstAndMore items={(batch.experiments ?? []).map(experimentLabel)} />
  );
}

export function BatchTypesCell({ batch }: { batch: TestRunBatchSummary }) {
  return <FirstAndMore items={batchSetTypes(batch)} badge />;
}
