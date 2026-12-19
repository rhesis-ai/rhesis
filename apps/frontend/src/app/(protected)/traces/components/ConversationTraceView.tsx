'use client';

import { annotationsByTurn } from '@/components/annotations/annotation-summary';
import { useState, useEffect, useMemo } from 'react';
import { createPortal } from 'react-dom';
import {
  Alert,
  Box,
  CircularProgress,
  IconButton,
  Tooltip,
} from '@mui/material';
import ScienceOutlinedIcon from '@mui/icons-material/ScienceOutlined';
import {
  TraceDetailResponse,
  SpanNode,
} from '@/utils/api-client/interfaces/telemetry';
import type {
  ConversationTurn,
  TestResultDetail,
} from '@/utils/api-client/interfaces/test-results';
import {
  conversationToMessages,
  reconstructConversationFromSpans,
  traceMetricsFromSpans,
  turnChecksFromSpans,
} from '@/utils/conversation-from-spans';
import {
  isSentTurn,
  mergeSpanFilesIntoConversation,
  turnsOfResult,
} from '@/utils/test-output';
import { KEEP_AS, type KeepAs } from '@/utils/spec-from-conversation';
import type { ConversationMessage } from '@/utils/api-client/interfaces/tests';
import CreateTestFromConversationDrawer from '@/components/tests/CreateTestFromConversationDrawer';
import { useNotifications } from '@/components/common/NotificationContext';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import type { FileResponse } from '@/utils/api-client/interfaces/file';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import ConversationHistory from '@/components/common/ConversationHistory';
import {
  DeletedEntityAlert,
  type DeletedEntityData,
} from '@/components/common/DeletedEntityAlert';
import {
  getDeletedEntityData,
  isDeletedEntityError,
} from '@/utils/entity-error-handler';

interface ConversationTraceViewProps {
  trace: TraceDetailResponse;
  onSpanSelect?: (span: SpanNode) => void;
  rootSpans?: SpanNode[];
  /** Opens a turn that may live in another trace; replaces selecting the n-th root span. */
  onTurnClick?: (turnNumber: number) => void;
  onAnnotateTurn?: (turnNumber: number, turnPassed?: boolean) => void;
  /** The turn whose span is open in the details panel; highlighted. */
  selectedTurn?: number | null;
  /** Where the view's actions go, e.g. the parent's toolbar; inline above the turns when absent. */
  actionsContainer?: HTMLElement | null;
}

function deletedTestResultFallback(testResultId: string): DeletedEntityData {
  return {
    model_name: 'TestResult',
    model_name_display: 'Test Result',
    item_id: testResultId,
    table_name: 'test_result',
    restore_url: `/recycle/test_result/${testResultId}/restore`,
    message: 'The test for this trace no longer exists.',
  };
}

export default function ConversationTraceView({
  trace,
  onSpanSelect,
  rootSpans,
  onTurnClick,
  onAnnotateTurn,
  selectedTurn = null,
  actionsContainer = null,
}: ConversationTraceViewProps) {
  const notifications = useNotifications();
  const canCreateTest = useCan(Capability.Test.CREATE);
  const [testDraft, setTestDraft] = useState<{
    messages: ConversationMessage[];
    keepAs: KeepAs;
  } | null>(null);
  const [testResult, setTestResult] = useState<TestResultDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [deletedTestResult, setDeletedTestResult] =
    useState<DeletedEntityData | null>(null);
  const [spanFiles, setSpanFiles] = useState<FileResponse[][]>([]);
  const rootSpanIds = rootSpans?.map(s => s.span_id).join(',') ?? '';

  useEffect(() => {
    setLoading(true);
    setError(null);
    setDeletedTestResult(null);
    setSpanFiles([]);
    setTestResult(null);

    const load = async () => {
      const clientFactory = new ApiClientFactory();
      let result: TestResultDetail | null = null;
      let deleted: DeletedEntityData | null = null;
      let fetchError: string | null = null;

      if (trace.test_result?.id) {
        try {
          result = await clientFactory
            .getTestResultsClient()
            .getTestResult(trace.test_result.id);
        } catch (err: unknown) {
          if (isDeletedEntityError(err)) {
            deleted =
              getDeletedEntityData(err) ??
              deletedTestResultFallback(trace.test_result.id);
          } else {
            fetchError =
              err instanceof Error
                ? err.message
                : 'Failed to fetch test result details';
            console.error('Failed to fetch test result:', err);
          }
        }
      }

      let files: FileResponse[][] = [];
      if (rootSpans) {
        files = await Promise.all(
          rootSpans.map(async span => {
            if (!span.id) return [] as FileResponse[];
            try {
              return await clientFactory.getFilesClient().getSpanFiles(span.id);
            } catch {
              return [] as FileResponse[];
            }
          })
        );
      }

      setTestResult(result);
      setDeletedTestResult(deleted);
      setError(fetchError);
      setSpanFiles(files);
      setLoading(false);
    };

    void load();
    // Keyed on the spans' ids rather than the array: the parent passes a new array on every
    // render, and the conversation's spans can arrive after the trace itself.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [trace.trace_id, trace.test_result?.id, rootSpanIds]);

  // A result's turn reviews, then the trace's own, which win on the same turn.
  const turnAnnotationMap = useMemo(
    () =>
      new Map([
        ...annotationsByTurn(testResult?.annotation_summary),
        ...annotationsByTurn(
          rootSpans?.find(s => s.annotation_summary)?.annotation_summary
        ),
      ]),
    [testResult?.annotation_summary, rootSpans]
  );

  // A production conversation's turns are coloured by each turn root's own metrics.
  const spanTurnChecks = useMemo(
    () => (rootSpans ? turnChecksFromSpans(rootSpans) : undefined),
    [rootSpans]
  );

  if (loading) {
    return (
      <Box
        sx={{
          display: 'flex',
          justifyContent: 'center',
          alignItems: 'center',
          height: '100%',
          p: 4,
        }}
      >
        <CircularProgress size={32} />
      </Box>
    );
  }

  const deletedTestWarning = deletedTestResult ? (
    <Box sx={{ p: 2, flexShrink: 0 }}>
      <DeletedEntityAlert entityData={deletedTestResult} />
    </Box>
  ) : null;

  const fetchErrorWarning = error ? (
    <Box sx={{ p: 2, flexShrink: 0 }}>
      <Alert severity="error">{error}</Alert>
    </Box>
  ) : null;

  // A test result's stored turns when it has them, else the trace's own.
  const conversationSummary = testResult
    ? turnsOfResult(testResult, spanFiles)
    : [];
  const turns =
    conversationSummary.length > 0
      ? conversationSummary
      : mergeSpanFilesIntoConversation(
          reconstructConversationFromSpans(rootSpans ?? []),
          spanFiles
        );

  const handleResponseClick = (turnNumber: number) => {
    if (onTurnClick) {
      onTurnClick(turnNumber);
    } else if (onSpanSelect && rootSpans) {
      const spanIndex = turnNumber - 1;
      if (spanIndex >= 0 && spanIndex < rootSpans.length) {
        onSpanSelect(rootSpans[spanIndex]);
      }
    }
  };

  // Turns the result kept as given history stay given, so the draft reproduces its test.
  const draftOf = (picked: ConversationTurn[]) =>
    setTestDraft({
      messages: conversationToMessages(picked),
      keepAs: picked.slice(0, -1).some(turn => !isSentTurn(turn))
        ? KEEP_AS.GIVEN
        : KEEP_AS.WRITTEN,
    });

  const createTestButton = (
    <Tooltip title="Save the conversation as a test">
      <IconButton
        size="small"
        aria-label="Save the conversation as a test"
        onClick={() => draftOf(turns)}
      >
        <ScienceOutlinedIcon fontSize="small" />
      </IconButton>
    </Tooltip>
  );

  if (turns.length === 0) {
    return (
      <Box sx={{ p: 3 }}>
        {deletedTestWarning}
        {fetchErrorWarning}
        {!deletedTestWarning && !fetchErrorWarning && (
          <Alert severity="info">
            No conversation data is available from this trace.
          </Alert>
        )}
      </Box>
    );
  }

  return (
    <Box
      sx={{
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        minHeight: 0,
      }}
    >
      {deletedTestWarning}
      {fetchErrorWarning}
      {canCreateTest &&
        (actionsContainer ? (
          createPortal(createTestButton, actionsContainer)
        ) : (
          <Box
            sx={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'flex-end',
              px: 1.5,
              pt: 0.5,
            }}
          >
            {createTestButton}
          </Box>
        ))}
      <Box sx={{ flex: 1, minHeight: 0, overflow: 'auto' }}>
        <ConversationHistory
          conversationSummary={turns}
          metrics={
            conversationSummary.length > 0
              ? testResult?.test_metrics?.metrics
              : rootSpans && traceMetricsFromSpans(rootSpans)
          }
          metricResults={
            conversationSummary.length > 0
              ? testResult?.metric_results
              : undefined
          }
          turnChecks={
            conversationSummary.length === 0 ? spanTurnChecks : undefined
          }
          project={trace.project}
          onResponseClick={
            onTurnClick || (onSpanSelect && rootSpans)
              ? handleResponseClick
              : undefined
          }
          onAnnotateTurn={onAnnotateTurn}
          onCreateTestFromTurn={
            canCreateTest
              ? turnNumber => {
                  const at = turns.findIndex(t => t.turn === turnNumber);
                  if (at >= 0) draftOf(turns.slice(0, at + 1));
                }
              : undefined
          }
          maxHeight="100%"
          turnAnnotationMap={turnAnnotationMap}
          density="compact"
          selectedTurn={selectedTurn}
        />
      </Box>
      {testDraft && (
        <CreateTestFromConversationDrawer
          open
          onClose={() => setTestDraft(null)}
          messages={testDraft.messages}
          initialKeepAs={testDraft.keepAs}
          endpointId={trace.endpoint?.id}
          onSuccess={() =>
            notifications.show('Test created successfully', {
              severity: 'success',
              autoHideDuration: 4000,
            })
          }
        />
      )}
    </Box>
  );
}
