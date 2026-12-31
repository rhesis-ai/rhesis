'use client';

import * as React from 'react';
import Box from '@mui/material/Box';
import FormControlLabel from '@mui/material/FormControlLabel';
import FormHelperText from '@mui/material/FormHelperText';
import Switch from '@mui/material/Switch';

export const NEEDS_EXPECTED_RESPONSE_LABEL = 'Needs an expected response';

export const NEEDS_EXPECTED_RESPONSE_HINT =
  'Tests without an expected response, and live traces, get the result "not applicable". Multi-turn tests leave this judge out. It can only judge each turn or the whole run.';

const OFF_HINT =
  'The judge sees the expected response when a test has one, and still gives a verdict when it has none.';

interface NeedsExpectedResponseFieldProps {
  value: boolean;
  onChange: (value: boolean) => void;
}

/** Whether the judge gives a verdict only where there is an expected response. */
export default function NeedsExpectedResponseField({
  value,
  onChange,
}: NeedsExpectedResponseFieldProps) {
  const id = React.useId();
  return (
    <Box>
      <FormControlLabel
        control={
          <Switch
            checked={value}
            onChange={event => onChange(event.target.checked)}
            slotProps={{
              input: { role: 'switch', 'aria-describedby': `${id}-hint` },
            }}
          />
        }
        label={NEEDS_EXPECTED_RESPONSE_LABEL}
      />
      <FormHelperText id={`${id}-hint`} aria-live="polite">
        {value ? NEEDS_EXPECTED_RESPONSE_HINT : OFF_HINT}
      </FormHelperText>
    </Box>
  );
}
