'use client';

import * as React from 'react';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  Switch,
  Typography,
} from '@mui/material';
import { useNotifications } from '@/components/common/NotificationContext';
import ExpectedToolCallsList from '@/components/tests/ExpectedToolCallsList';
import {
  useSaveTestSpec,
  useTestDetail,
  useTraceToolCalls,
} from '@/hooks/useExpectedToolCalls';
import {
  type ExpectedToolCall,
  type TraceToolCalls,
  withoutArguments,
} from '@/utils/api-client/interfaces/expected-tool-calls';
import type { TestSpec } from '@/utils/api-client/interfaces/test-spec';
import { specOfTest } from '@/utils/api-client/test-spec-api';
import { isGiven } from '@/utils/test-spec';

export const COPY_TOOL_CALLS_LABEL = 'Use these as expected tool calls';
const TITLE_ID = 'copy-tool-calls-title';
const NO_EXPECTATION = 'No expected tool calls yet.';

interface CopyToolCallsDialogProps {
  open: boolean;
  onClose: () => void;
  traceId: string;
  projectId: string;
  testId: string;
}

/**
 * Where the trace's calls go. A test without a simulation takes them turn by turn, on its
 * written turns; a simulated test takes the whole run's calls on the conversation, since a
 * simulated turn carries no expectations of its own.
 */
function byTurn(spec: TestSpec): boolean {
  return !spec.simulation && spec.turns.length > 0;
}

function proposed(
  found: TraceToolCalls,
  spec: TestSpec,
  keepArguments: boolean
): Array<ExpectedToolCall[] | null> {
  const lists = byTurn(spec)
    ? spec.turns.map((_, i) =>
        found.per_turn
          ? (found.per_turn[i] ?? null)
          : i === 0
            ? found.tool_calls
            : null
      )
    : [found.tool_calls];
  return keepArguments
    ? lists
    : lists.map(calls => (calls ? withoutArguments(calls) : null));
}

function currentLists(spec: TestSpec): Array<ExpectedToolCall[] | null> {
  return byTurn(spec)
    ? spec.turns.map(turn => turn.expect?.tool_calls ?? null)
    : [spec.expect.tool_calls ?? null];
}

/** `spec` expecting `lists`: on its written turns, or on the conversation. */
function withCalls(
  spec: TestSpec,
  lists: Array<ExpectedToolCall[] | null>
): TestSpec {
  if (!byTurn(spec)) {
    return { ...spec, expect: { ...spec.expect, tool_calls: lists[0] } };
  }
  return {
    ...spec,
    // The conversation then expects its turns' calls joined.
    expect: { ...spec.expect, tool_calls: null },
    turns: spec.turns.map((turn, i) =>
      isGiven(turn)
        ? turn
        : { ...turn, expect: { ...turn.expect, tool_calls: lists[i] } }
    ),
  };
}

interface SideProps {
  heading: string;
  lists: Array<ExpectedToolCall[] | null>;
  multiTurn: boolean;
  noExpectation?: string;
  /** A multi-turn test's own list for the whole conversation. */
  wholeConversation?: ExpectedToolCall[] | null;
}

function Side({
  heading,
  lists,
  multiTurn,
  noExpectation,
  wholeConversation = null,
}: SideProps) {
  const headingId = React.useId();
  return (
    <Box role="group" aria-labelledby={headingId} sx={{ flex: 1, minWidth: 0 }}>
      <Typography
        id={headingId}
        variant="subtitle2"
        component="p"
        sx={{ mb: 1 }}
      >
        {heading}
      </Typography>
      {wholeConversation && (
        <Box sx={{ mb: 1.5 }}>
          <Typography variant="caption" color="text.secondary">
            The whole conversation
          </Typography>
          <ExpectedToolCallsList
            calls={wholeConversation}
            label={`${heading}, the whole conversation`}
          />
        </Box>
      )}
      {lists.length === 0 ? (
        <Typography variant="body2" color="text.secondary">
          {wholeConversation
            ? 'No calls are set turn by turn.'
            : (noExpectation ?? NO_EXPECTATION)}
        </Typography>
      ) : (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
          {lists.map((calls, index) => (
            // Turns are positional and never reordered here.
            // eslint-disable-next-line react/no-array-index-key
            <Box key={index}>
              {multiTurn && (
                <Typography variant="caption" color="text.secondary">
                  Turn {index + 1}
                </Typography>
              )}
              <ExpectedToolCallsList
                calls={calls}
                label={multiTurn ? `${heading}, turn ${index + 1}` : heading}
                noExpectation={noExpectation}
              />
            </Box>
          ))}
        </Box>
      )}
    </Box>
  );
}

/**
 * Shows a trace's tool calls next to the test's current expectation, and on confirm makes
 * them the test's expected tool calls: turn by turn on a scripted test, dropping the
 * conversation's own list, or on the conversation of a simulated test.
 */
export default function CopyToolCallsDialog({
  open,
  onClose,
  traceId,
  projectId,
  testId,
}: CopyToolCallsDialogProps) {
  const notifications = useNotifications();
  const [keepArguments, setKeepArguments] = React.useState(true);
  const toolCalls = useTraceToolCalls(traceId, projectId, open);
  const test = useTestDetail(testId, open);
  const save = useSaveTestSpec(testId);

  const loading = toolCalls.isLoading || test.isLoading;
  const failed = toolCalls.isError || test.isError;
  // The whole configuration is saved back, so wait for the fresh read of the test.
  const refreshing = toolCalls.isFetching || test.isFetching;
  const spec = test.data ? specOfTest(test.data) : null;
  const multiTurn = !!spec && byTurn(spec) && spec.turns.length > 1;
  const wholeConversation =
    spec && byTurn(spec) ? (spec.expect.tool_calls ?? null) : null;
  const next =
    toolCalls.data && spec
      ? proposed(toolCalls.data, spec, keepArguments)
      : null;

  const handleConfirm = async () => {
    if (!next || !spec) return;
    try {
      await save.mutateAsync(withCalls(spec, next));
      notifications.show('Expected tool calls saved on the test', {
        severity: 'success',
        autoHideDuration: 4000,
      });
      onClose();
    } catch {
      notifications.show('Could not save the expected tool calls', {
        severity: 'error',
        autoHideDuration: 4000,
      });
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      maxWidth="md"
      fullWidth
      aria-labelledby={TITLE_ID}
    >
      <DialogTitle id={TITLE_ID}>{COPY_TOOL_CALLS_LABEL}</DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
        {loading && (
          <Box
            role="status"
            sx={{ display: 'flex', gap: 1, alignItems: 'center' }}
          >
            <CircularProgress size={20} aria-hidden />
            <Typography variant="body2">Reading the trace…</Typography>
          </Box>
        )}
        {failed && (
          <Alert severity="error">
            Could not read the trace&apos;s tool calls or the test.
          </Alert>
        )}
        {next && (
          <>
            <Typography variant="body2" color="text.secondary">
              The calls this trace made replace the test&apos;s expected tool
              calls. The Tool Call Trajectory metric then compares later runs
              with them.
            </Typography>
            {next.every(calls => !calls?.length) && (
              <Alert severity="info">
                This trace made no tool calls. Saving expects the endpoint to
                call no tools.
              </Alert>
            )}
            {wholeConversation && (
              <Alert severity="warning">
                Saving also removes the test&apos;s list for the whole
                conversation, so the conversation and the whole run expect the
                turns&apos; calls in order.
              </Alert>
            )}
            <FormControlLabel
              control={
                <Switch
                  checked={keepArguments}
                  onChange={e => setKeepArguments(e.target.checked)}
                />
              }
              label="Keep the arguments"
            />
            <Typography variant="caption" color="text.secondary">
              Without arguments, a call matches whatever arguments it gets.
              Leave them out when they change from run to run, like ids or
              dates.
            </Typography>
            <Box
              sx={{
                display: 'flex',
                gap: 3,
                flexDirection: { xs: 'column', md: 'row' },
              }}
            >
              <Side
                heading="From this trace"
                lists={next}
                multiTurn={multiTurn}
              />
              <Side
                heading="The test's current calls"
                lists={spec ? currentLists(spec) : []}
                multiTurn={multiTurn}
                wholeConversation={wholeConversation}
              />
            </Box>
          </>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button
          variant="contained"
          onClick={handleConfirm}
          disabled={!next || refreshing || save.isPending}
        >
          Save as expected calls
        </Button>
      </DialogActions>
    </Dialog>
  );
}
