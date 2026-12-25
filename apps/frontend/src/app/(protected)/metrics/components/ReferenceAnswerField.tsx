'use client';

import * as React from 'react';
import Box from '@mui/material/Box';
import FormControlLabel from '@mui/material/FormControlLabel';
import FormHelperText from '@mui/material/FormHelperText';
import Switch from '@mui/material/Switch';

export const REFERENCE_ANSWER_LABEL = 'Needs a reference answer';

export const REFERENCE_ANSWER_HINT =
  'The judge compares with the expected response of a single-turn test, so it can only judge each turn or the whole run. Without an expected response, and on live traces, the result is "not applicable".';

const TARGET_HINT =
  "The current target can't be compared with a reference answer. To turn this on, judge each turn or the whole run.";

interface ReferenceAnswerFieldProps {
  value: boolean;
  onChange: (value: boolean) => void;
  /** Whether the metric's target can be compared with a reference answer. */
  targetFits: boolean;
}

/** Whether the judge gives a verdict only where there is a reference answer. */
export default function ReferenceAnswerField({
  value,
  onChange,
  targetFits,
}: ReferenceAnswerFieldProps) {
  const id = React.useId();
  // One that is on can always be turned off.
  const disabled = !targetFits && !value;
  return (
    <Box data-testid="reference-answer-field">
      <FormControlLabel
        disabled={disabled}
        control={
          <Switch
            checked={value}
            onChange={event => onChange(event.target.checked)}
            slotProps={{
              input: { role: 'switch', 'aria-describedby': `${id}-hint` },
            }}
          />
        }
        label={REFERENCE_ANSWER_LABEL}
      />
      <FormHelperText id={`${id}-hint`}>
        {targetFits ? REFERENCE_ANSWER_HINT : TARGET_HINT}
      </FormHelperText>
    </Box>
  );
}
