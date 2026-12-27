'use client';

import * as React from 'react';
import Box from '@mui/material/Box';
import FormControlLabel from '@mui/material/FormControlLabel';
import FormHelperText from '@mui/material/FormHelperText';
import Switch from '@mui/material/Switch';

export const REFERENCE_ANSWER_LABEL = 'Needs a reference answer';

export const REFERENCE_ANSWER_HINT =
  'Each turn is compared with its own expected response. Without one, and on live traces, the result is "not applicable". It can judge each turn, the conversation or the whole run, not a single step.';

const OFF_HINT =
  'The judge sees the expected response when a test has one, and still gives a verdict when it has none.';

const TARGET_HINT =
  "The current target can't be compared with a reference answer. To turn this on, judge each turn, the conversation or the whole run.";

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
  const offHint = targetFits ? OFF_HINT : TARGET_HINT;
  return (
    <Box>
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
      <FormHelperText id={`${id}-hint`} aria-live="polite">
        {value ? REFERENCE_ANSWER_HINT : offHint}
      </FormHelperText>
    </Box>
  );
}
