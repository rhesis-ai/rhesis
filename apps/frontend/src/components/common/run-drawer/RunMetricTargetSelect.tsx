'use client';

import React from 'react';
import { FormControl, InputLabel, MenuItem, Select } from '@mui/material';
import { drawerOutlinedFieldSx } from '@/components/common/drawerFormFieldSx';
import { useMetricTargets } from '@/hooks/useLookups';
import { formatMetricTarget, offeredTargets } from '@/utils/metric-targets';
import type { SelectedMetric } from './run-drawer-types';

/** The select's value for "the metric's own target". */
const OWN_TARGET = '';

interface RunMetricTargetSelectProps {
  metric: SelectedMetric;
  onChange: (target: string | undefined) => void;
}

/**
 * What one metric judges in this re-score only. Presets only; a narrower
 * target (a tool name, conditions) goes through the API, MCP or SDK.
 */
export default function RunMetricTargetSelect({
  metric,
  onChange,
}: RunMetricTargetSelectProps) {
  const labelId = React.useId();
  const { data: choices = [] } = useMetricTargets();
  const offered = offeredTargets(choices, {
    supported: metric.supportedTargets,
  });
  const own = metric.savedTarget
    ? `Its own target (${formatMetricTarget({ on: metric.savedTarget }, choices)})`
    : 'Its own target';
  const label = `Target for ${metric.name}`;

  return (
    <FormControl fullWidth size="small" sx={drawerOutlinedFieldSx}>
      <InputLabel id={labelId} shrink>
        {label}
      </InputLabel>
      <Select
        labelId={labelId}
        label={label}
        notched
        displayEmpty
        value={metric.target ?? OWN_TARGET}
        onChange={e => onChange(e.target.value || undefined)}
      >
        <MenuItem value={OWN_TARGET}>{own}</MenuItem>
        {offered
          .filter(choice => choice.on !== metric.savedTarget)
          .map(choice => (
            <MenuItem key={choice.on} value={choice.on}>
              {choice.label}
            </MenuItem>
          ))}
      </Select>
    </FormControl>
  );
}
