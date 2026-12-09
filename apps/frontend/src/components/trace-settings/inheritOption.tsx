import * as React from 'react';
import { Box, ListItemText, MenuItem } from '@mui/material';
import { INHERIT } from './trace-settings';

/**
 * The first option of a trace setting's select: the inherited value, named in full.
 * A function, not a component, because MUI's Select reads its options' `value` props.
 */
export function inheritOption(label: string, value: string) {
  return (
    <MenuItem value={INHERIT}>
      <ListItemText primary={label} secondary={value} />
    </MenuItem>
  );
}

/** `renderValue` for a trace setting's select: the inherited value reads "30 days (default)". */
export function renderSettingValue(
  format: (raw: string) => string,
  inheritedValue: string
) {
  return function SettingValue(raw: unknown) {
    if (raw !== INHERIT) return format(String(raw));
    return (
      <>
        {inheritedValue}{' '}
        <Box component="span" sx={{ color: 'text.secondary' }}>
          (default)
        </Box>
      </>
    );
  };
}
