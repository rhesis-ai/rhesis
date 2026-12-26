'use client';

import * as React from 'react';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import IconButton from '@mui/material/IconButton';
import Paper from '@mui/material/Paper';
import Typography from '@mui/material/Typography';
import AddIcon from '@mui/icons-material/Add';
import CloseIcon from '@mui/icons-material/Close';
import AutoGraphIcon from '@mui/icons-material/AutoGraph';
import SelectMetricsDialog, {
  type SelectedMetricChoice,
} from '@/components/common/SelectMetricsDialog';
import type { UUID } from 'crypto';
import { BORDER_RADIUS } from '@/styles/theme';
import type { RescoredMetric } from '@/utils/api-client/interfaces/trace-rescore';

interface RescoreMetricsProps {
  metrics: RescoredMetric[];
  onAdd: (metric: RescoredMetric) => void;
  onRemove: (id: string) => void;
}

/**
 * The metrics the re-score judges with. Any metric available in the project can be
 * added, the same picker the run drawer uses; a metric judged here is not added to the
 * project's trace metrics, so what judges new traces afterwards is unchanged.
 */
export default function RescoreMetrics({
  metrics,
  onAdd,
  onRemove,
}: RescoreMetricsProps) {
  const [picking, setPicking] = React.useState(false);

  const add = (choice: SelectedMetricChoice) => {
    onAdd({ id: String(choice.id), name: choice.name });
    setPicking(false);
  };

  return (
    <Box
      component="section"
      aria-label="Metrics"
      sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}
    >
      {metrics.map(metric => (
        <Paper
          key={metric.id}
          variant="outlined"
          sx={{
            display: 'flex',
            alignItems: 'center',
            gap: 1.5,
            px: 1.5,
            py: 1,
            borderRadius: BORDER_RADIUS.sm,
          }}
        >
          <AutoGraphIcon fontSize="small" sx={{ color: 'primary.main' }} />
          <Typography variant="body2" sx={{ flex: 1 }}>
            {metric.name}
          </Typography>
          <IconButton
            size="small"
            aria-label={`Remove ${metric.name}`}
            onClick={() => onRemove(metric.id)}
          >
            <CloseIcon fontSize="small" />
          </IconButton>
        </Paper>
      ))}

      {metrics.length === 0 && (
        <Typography variant="body2" color="text.secondary">
          No metrics chosen. Add at least one to re-score with.
        </Typography>
      )}

      <Button
        variant="outlined"
        startIcon={<AddIcon />}
        onClick={() => setPicking(true)}
      >
        Add metric
      </Button>

      <SelectMetricsDialog
        open={picking}
        onClose={() => setPicking(false)}
        onSelect={add}
        excludeMetricIds={metrics.map(m => m.id as UUID)}
        title="Add a metric"
        subtitle="Judge these traces with any metric, not only the project's own."
      />
    </Box>
  );
}
