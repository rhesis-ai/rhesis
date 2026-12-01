'use client';

import React from 'react';
import { FormControl, InputLabel, MenuItem, Select } from '@mui/material';
import { drawerOutlinedFieldSx } from '@/components/common/drawerFormFieldSx';
import { useMetricTargets } from '@/hooks/useLookups';
import { useMetricDetail } from '@/hooks/useMetricDetail';
import type { MetricTarget } from '@/utils/api-client/interfaces/metric';
import { formatMetricTarget, offeredTargets } from '@/utils/metric-targets';
import type { SelectedMetric } from './run-drawer-types';

/** The select's value for "the metric's own target". */
const OWN_TARGET = '';

interface RunMetricTargetSelectProps {
  metric: SelectedMetric;
  onChange: (target: MetricTarget | undefined) => void;
}

/**
 * What one metric judges in this re-score only. Presets only; a narrower
 * target (a tool name, conditions) goes through the API, MCP or SDK, and a
 * re-run keeps one it was given until another is picked.
 */
export default function RunMetricTargetSelect({
  metric,
  onChange,
}: RunMetricTargetSelectProps) {
  const labelId = React.useId();
  const { data: choices = [] } = useMetricTargets();
  // A metric carried over from an earlier run comes without what it can take.
  const known = metric.supportedTargets !== undefined;
  const { data: detail } = useMetricDetail(metric.id, !known);
  const supported = known
    ? metric.supportedTargets
    : (detail?.supported_targets ?? null);
  const saved = known
    ? metric.savedTarget
    : (detail?.config?.target?.on ?? null);
  const offered = offeredTargets(choices, { supported }).filter(
    choice => choice.on !== saved
  );
  const chosen = metric.target;
  const label = `Target for ${metric.name}`;
  const own = saved
    ? `Its own target (${formatMetricTarget({ on: saved }, choices)})`
    : 'Its own target';

  const change = (on: string) => {
    if (!on) return onChange(undefined);
    // Picking the target already chosen keeps its name and conditions.
    onChange(chosen?.on === on ? chosen : { on });
  };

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
        value={chosen?.on ?? OWN_TARGET}
        renderValue={on =>
          on && chosen ? formatMetricTarget(chosen, choices) : own
        }
        onChange={e => change(e.target.value)}
      >
        <MenuItem value={OWN_TARGET}>{own}</MenuItem>
        {chosen && !offered.some(choice => choice.on === chosen.on) && (
          <MenuItem value={chosen.on}>
            {formatMetricTarget(chosen, choices)}
          </MenuItem>
        )}
        {offered.map(choice => (
          <MenuItem key={choice.on} value={choice.on}>
            {chosen?.on === choice.on
              ? formatMetricTarget(chosen, choices)
              : choice.label}
          </MenuItem>
        ))}
      </Select>
    </FormControl>
  );
}
