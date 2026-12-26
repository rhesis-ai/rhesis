'use client';

import * as React from 'react';
import ToggleButton from '@mui/material/ToggleButton';
import ToggleButtonGroup from '@mui/material/ToggleButtonGroup';
import Tooltip from '@mui/material/Tooltip';
import type { RescoreScopeKind } from './rescore-scope';

interface RescoreScopeToggleProps {
  value: RescoreScopeKind;
  onChange: (kind: RescoreScopeKind) => void;
  /** Rows ticked in the list; none means the selected scope has nothing to offer. */
  selectedCount: number;
}

const NO_SELECTION = 'Tick traces in the list to re-score just those.';

/** Which traces the re-score covers. The filters are the default, as before. */
export default function RescoreScopeToggle({
  value,
  onChange,
  selectedCount,
}: RescoreScopeToggleProps) {
  const selectable = selectedCount > 0;
  const selected = (
    <span>
      <ToggleButton value="selected" disabled={!selectable}>
        Selected ({selectedCount})
      </ToggleButton>
    </span>
  );
  return (
    <ToggleButtonGroup
      exclusive
      size="small"
      value={value}
      aria-label="Traces to re-score"
      onChange={(_event, next: RescoreScopeKind | null) => {
        if (next) onChange(next);
      }}
    >
      <ToggleButton value="filters">These filters</ToggleButton>
      {selectable ? (
        selected
      ) : (
        <Tooltip title={NO_SELECTION}>{selected}</Tooltip>
      )}
      <ToggleButton value="everything">Everything</ToggleButton>
    </ToggleButtonGroup>
  );
}
