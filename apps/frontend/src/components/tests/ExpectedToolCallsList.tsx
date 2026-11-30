'use client';

import { Box, Typography } from '@mui/material';
import type { ExpectedToolCall } from '@/utils/api-client/interfaces/expected-tool-calls';

interface ExpectedToolCallsListProps {
  calls: ExpectedToolCall[] | null;
  /** Accessible name of the list, e.g. "Expected tool calls, turn 2". */
  label: string;
  /** Shown when `calls` is null: the test sets no expectation. */
  noExpectation?: string;
}

const NO_CALLS = 'Expects no tool calls.';
const NO_EXPECTATION = 'No expectation.';
const ANY_ARGUMENTS = 'any arguments';

/** A read-only list of expected tool calls, in order, with their arguments. */
export default function ExpectedToolCallsList({
  calls,
  label,
  noExpectation = NO_EXPECTATION,
}: ExpectedToolCallsListProps) {
  if (calls === null) {
    return (
      <Typography variant="body2" color="text.secondary">
        {noExpectation}
      </Typography>
    );
  }
  if (calls.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        {NO_CALLS}
      </Typography>
    );
  }
  return (
    <Box
      component="ol"
      aria-label={label}
      sx={{ m: 0, pl: 3, display: 'flex', flexDirection: 'column', gap: 1 }}
    >
      {calls.map((call, index) => (
        // Read-only and never reordered here; the same name can repeat.
        // eslint-disable-next-line react/no-array-index-key
        <li key={`${call.name}-${index}`}>
          <Typography
            variant="body2"
            component="span"
            sx={theme => ({
              fontFamily: theme.typography.fontFamilyCode,
              fontWeight: 600,
            })}
          >
            {call.name}
          </Typography>
          {call.arguments ? (
            <Typography
              variant="body2"
              component="pre"
              sx={theme => ({
                fontFamily: theme.typography.fontFamilyCode,
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
                m: 0,
                mt: 0.5,
                color: 'text.secondary',
              })}
            >
              {JSON.stringify(call.arguments, null, 2)}
            </Typography>
          ) : (
            <Typography
              variant="body2"
              component="span"
              color="text.secondary"
              sx={{ ml: 1 }}
            >
              {ANY_ARGUMENTS}
            </Typography>
          )}
        </li>
      ))}
    </Box>
  );
}
