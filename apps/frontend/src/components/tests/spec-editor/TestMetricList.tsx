'use client';

import * as React from 'react';
import { Box, Button, Chip, Typography } from '@mui/material';
import { visuallyHidden } from '@mui/utils';
import AddIcon from '@mui/icons-material/Add';
import CancelIcon from '@mui/icons-material/Cancel';
import { sectionEditButtonSx } from '@/components/common/SectionCardActions';
import { rem } from '@/styles/theme-constants';
import type { MetricTarget } from '@/utils/api-client/interfaces/metric';
import type { TestMetric } from '@/utils/api-client/interfaces/test-spec';
import TestMetricDialog from './TestMetricDialog';
import { METRIC_COPY } from './strings';

interface TestMetricListProps {
  label: string;
  /** The metrics shown here: those on one turn, or on the conversation. */
  metrics: TestMetric[];
  /** Every metric on the test, for the name check. */
  allMetrics: TestMetric[];
  defaultTarget: MetricTarget;
  isEditing: boolean;
  onChange: (metrics: TestMetric[]) => void;
}

/** A test's own metrics in one place, as chips; in edit mode, added and edited in a dialog. */
export default function TestMetricList({
  label,
  metrics,
  allMetrics,
  defaultTarget,
  isEditing,
  onChange,
}: TestMetricListProps) {
  const labelId = React.useId();
  const removeHintId = React.useId();
  // undefined: closed; null: adding.
  const [editing, setEditing] = React.useState<TestMetric | null | undefined>(
    undefined
  );

  if (!isEditing && metrics.length === 0) return null;

  const handleSave = (metric: TestMetric) => {
    const exists = allMetrics.some(m => m.id === metric.id);
    onChange(
      exists
        ? allMetrics.map(m => (m.id === metric.id ? metric : m))
        : [...allMetrics, metric]
    );
    setEditing(undefined);
  };

  return (
    <Box role="group" aria-labelledby={labelId}>
      <Typography id={labelId} variant="subtitle2" component="p" sx={{ mb: 1 }}>
        {label}
      </Typography>
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
        {metrics.map(metric =>
          isEditing ? (
            <Chip
              key={metric.id}
              label={metric.name}
              onClick={() => setEditing(metric)}
              onDelete={() =>
                onChange(allMetrics.filter(m => m.id !== metric.id))
              }
              aria-label={METRIC_COPY.EDIT(metric.name)}
              aria-describedby={removeHintId}
              deleteIcon={
                <CancelIcon titleAccess={METRIC_COPY.REMOVE(metric.name)} />
              }
            />
          ) : (
            <Chip key={metric.id} label={metric.name} />
          )
        )}
        {isEditing && (
          <Button
            size="small"
            variant="outlined"
            sx={sectionEditButtonSx}
            startIcon={<AddIcon sx={{ fontSize: rem(20) }} />}
            onClick={() => setEditing(null)}
          >
            {METRIC_COPY.ADD}
          </Button>
        )}
      </Box>
      {isEditing && (
        <Box component="span" id={removeHintId} sx={visuallyHidden}>
          {METRIC_COPY.REMOVE_HINT}
        </Box>
      )}
      {editing !== undefined && (
        <TestMetricDialog
          open
          metric={editing}
          defaultTarget={defaultTarget}
          takenNames={allMetrics
            .filter(m => m.id !== editing?.id)
            .map(m => m.name)}
          onClose={() => setEditing(undefined)}
          onSave={handleSave}
        />
      )}
    </Box>
  );
}
