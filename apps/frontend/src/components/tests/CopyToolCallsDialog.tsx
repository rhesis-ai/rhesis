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
import { isMultiTurnTest } from '@/constants/test-types';
import {
  useSaveTestConfiguration,
  useTestDetail,
  useTraceToolCalls,
} from '@/hooks/useExpectedToolCalls';
import {
  type ExpectedToolCall,
  type ExpectedToolCallsPerTurn,
  type TraceToolCalls,
  readExpectedToolCalls,
  readExpectedToolCallsPerTurn,
  withExpectedToolCalls,
  withoutArguments,
} from '@/utils/api-client/interfaces/expected-tool-calls';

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

/** What the copy would save: one list, or a list per turn on a multi-turn test. */
function proposed(
  found: TraceToolCalls,
  multiTurn: boolean,
  keepArguments: boolean
): ExpectedToolCall[][] {
  const lists = multiTurn
    ? (found.per_turn ?? [found.tool_calls])
    : [found.tool_calls];
  return keepArguments ? lists : lists.map(withoutArguments);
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

function currentLists(
  config: unknown,
  multiTurn: boolean
): ExpectedToolCallsPerTurn {
  if (multiTurn) return readExpectedToolCallsPerTurn(config) ?? [];
  const calls = readExpectedToolCalls(config);
  return calls === null ? [] : [calls];
}

/**
 * Shows a trace's tool calls next to the test's current expectation, and on confirm makes
 * them the test's expected tool calls. On a multi-turn test they replace the calls per
 * turn, and the list for the whole conversation is dropped, so the conversation expects
 * its turns' calls joined.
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
  const save = useSaveTestConfiguration(testId);

  const loading = toolCalls.isLoading || test.isLoading;
  const failed = toolCalls.isError || test.isError;
  // The whole configuration is saved back, so wait for the fresh read of the test.
  const refreshing = toolCalls.isFetching || test.isFetching;
  const multiTurn = isMultiTurnTest(test.data?.test_type?.type_value);
  const config = test.data?.test_configuration;
  const wholeConversation = multiTurn ? readExpectedToolCalls(config) : null;
  const next =
    toolCalls.data && test.data
      ? proposed(toolCalls.data, multiTurn, keepArguments)
      : null;

  const handleConfirm = async () => {
    if (!next) return;
    const saved = multiTurn
      ? withExpectedToolCalls(withExpectedToolCalls(config, { calls: null }), {
          perTurn: next,
        })
      : withExpectedToolCalls(config, { calls: next[0] });
    try {
      await save.mutateAsync(saved);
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
            {next.every(calls => calls.length === 0) && (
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
                lists={currentLists(config, multiTurn)}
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
