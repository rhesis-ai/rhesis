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
import { historyPlaces, replyExpect, userMessages } from '@/utils/test-spec';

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
 * Where the trace's calls go. A test without a simulation takes them reply by reply, by place;
 * a test with a simulation takes the whole run's calls on the whole test, since a simulated
 * reply carries no expectations of its own.
 */
function byReply(spec: TestSpec): boolean {
  return !spec.simulation && userMessages(spec).length > 0;
}

function proposed(
  found: TraceToolCalls,
  spec: TestSpec,
  keepArguments: boolean
): Array<ExpectedToolCall[] | null> {
  const lists = byReply(spec)
    ? userMessages(spec).map((_, place) => found.per_turn[place] ?? null)
    : [found.tool_calls];
  return keepArguments
    ? lists
    : lists.map(calls => (calls ? withoutArguments(calls) : null));
}

function currentLists(spec: TestSpec): Array<ExpectedToolCall[] | null> {
  return byReply(spec)
    ? userMessages(spec).map(
        (_, place) => replyExpect(spec.expect, place).tool_calls ?? null
      )
    : [spec.expect.tool_calls ?? null];
}

/** `spec` expecting `lists`: on its replies by place, or on the whole test. */
function withCalls(
  spec: TestSpec,
  lists: Array<ExpectedToolCall[] | null>
): TestSpec {
  if (!byReply(spec)) {
    return { ...spec, expect: { ...spec.expect, tool_calls: lists[0] } };
  }
  const history = new Set(historyPlaces(spec));
  return {
    ...spec,
    expect: {
      // The whole test then expects its replies' calls joined.
      tool_calls: null,
      replies: userMessages(spec).map((_, place) =>
        history.has(place)
          ? {}
          : { ...replyExpect(spec.expect, place), tool_calls: lists[place] }
      ),
    },
  };
}

interface SideProps {
  heading: string;
  lists: Array<ExpectedToolCall[] | null>;
  perReply: boolean;
  noExpectation?: string;
  /** A test's own list for the whole test, when it also expects calls per reply. */
  wholeTest?: ExpectedToolCall[] | null;
}

function Side({
  heading,
  lists,
  perReply,
  noExpectation,
  wholeTest = null,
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
      {wholeTest && (
        <Box sx={{ mb: 1.5 }}>
          <Typography variant="caption" color="text.secondary">
            The whole test
          </Typography>
          <ExpectedToolCallsList
            calls={wholeTest}
            label={`${heading}, the whole test`}
          />
        </Box>
      )}
      {lists.length === 0 ? (
        <Typography variant="body2" color="text.secondary">
          {wholeTest
            ? 'No calls are set reply by reply.'
            : (noExpectation ?? NO_EXPECTATION)}
        </Typography>
      ) : (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
          {lists.map((calls, index) => (
            // Replies are positional and never reordered here.
            // eslint-disable-next-line react/no-array-index-key
            <Box key={index}>
              {perReply && (
                <Typography variant="caption" color="text.secondary">
                  Reply {index + 1}
                </Typography>
              )}
              <ExpectedToolCallsList
                calls={calls}
                label={perReply ? `${heading}, reply ${index + 1}` : heading}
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
 * them the test's expected tool calls: reply by reply on a test without a simulation,
 * dropping the whole test's own list, or on the whole test when it has a simulation.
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
  const perReply = !!spec && byReply(spec) && userMessages(spec).length > 1;
  const wholeTest =
    spec && byReply(spec) ? (spec.expect.tool_calls ?? null) : null;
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
            {wholeTest && (
              <Alert severity="warning">
                Saving also removes the test&apos;s list for the whole test, so
                the whole test expects the replies&apos; calls in order.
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
                perReply={perReply}
              />
              <Side
                heading="The test's current calls"
                lists={spec ? currentLists(spec) : []}
                perReply={perReply}
                wholeTest={wholeTest}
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
