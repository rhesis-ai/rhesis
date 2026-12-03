'use client';

import { annotationsByTurn } from '@/components/annotations/annotation-summary';
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Box,
  Button,
  CircularProgress,
  Collapse,
  Typography,
} from '@mui/material';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import { SectionField, FormattedText } from '@/components/common/TestText';
import { BORDER_RADIUS } from '@/styles/theme-constants';
import type {
  ConversationTurn,
  TestResultDetail,
} from '@/utils/api-client/interfaces/test-results';
import type { FileResponse } from '@/utils/api-client/interfaces/file';
import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { useSession } from 'next-auth/react';
import ConversationHistory from '@/components/common/ConversationHistory';
import TraceDrawer from '@/app/(protected)/traces/components/TraceDrawer';
import {
  isTurnRoot,
  mergeSpanFilesIntoConversation,
  resolveConversationSummary,
  withExpectations,
  type TurnTraceTarget,
} from '@/utils/conversation-from-spans';
import type { TestSpec } from '@/utils/api-client/interfaces/test-spec';
import { loadConversationTurns } from '@/utils/conversation-traces';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
import { getEffectiveTestResultStatus } from '@/utils/test-result-status';
import { getEndpointFailure } from '@/utils/endpoint-failure';
import { specOfResult } from '@/utils/api-client/test-spec-api';
import { isConversationResult } from '@/utils/result-summary';

interface TestDetailConversationTabProps {
  test: TestResultDetail;
  project?: { icon?: string; useCase?: string; name?: string };
  projectName?: string;
  onAnnotateTurn?: (turnNumber: number, turnPassed?: boolean) => void;
  onConfirmAutomatedAnnotation?: () => void;
  isConfirmingAnnotation?: boolean;
  onShowEvaluation?: () => void;
  metricsSource?: string;
  onOverrideVerdict?: () => void;
  onUndoReview?: () => void;
  isUndoingReview?: boolean;
}

/** The scenario and instructions Penelope followed, closed until asked for. */
function SimulationSetup({ spec }: { spec: TestSpec }) {
  const [open, setOpen] = useState(false);
  const config = spec.simulation;
  if (!config?.scenario && !config?.instructions) return null;
  return (
    <Box
      sx={{
        px: 2,
        py: 1,
        borderRadius: BORDER_RADIUS.md,
        border: 1,
        borderColor: 'divider',
      }}
    >
      <Button
        size="small"
        color="inherit"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        endIcon={
          <ExpandMoreIcon
            sx={{ transform: open ? 'rotate(180deg)' : 'none' }}
          />
        }
        sx={{ textTransform: 'none', fontWeight: 600, px: 0 }}
      >
        <Typography variant="body2" component="span" fontWeight={600}>
          Simulation setup
        </Typography>
      </Button>
      <Collapse in={open} timeout="auto" unmountOnExit>
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2, py: 1.5 }}>
          {config.scenario && (
            <SectionField label="Scenario">
              <FormattedText text={config.scenario} />
            </SectionField>
          )}
          {config.instructions && (
            <SectionField label="Instructions">
              <FormattedText text={config.instructions} />
            </SectionField>
          )}
        </Box>
      </Collapse>
    </Box>
  );
}

/**
 * The one exchange as the result stored it, for results with no turns in their trace.
 * A rejected call shows what the endpoint sent back, not an empty reply.
 */
function storedExchange(test: TestResultDetail): ConversationTurn[] {
  const endpointFailure = getEndpointFailure(test.test_output);
  return [
    {
      turn: 1,
      timestamp: '',
      session_id: '',
      penelope_reasoning: '',
      penelope_message: specOfResult(test).turns[0]?.input ?? '',
      // `||`, not `??`: an empty-string output is what a rejected call leaves behind.
      target_response:
        test.test_output?.output ||
        endpointFailure?.responseBody ||
        endpointFailure?.summary ||
        '',
      // Whether the call went through; the result's own verdict shows in the header.
      success:
        !endpointFailure && getEffectiveTestResultStatus(test) !== 'Error',
    },
  ];
}

export default function TestDetailConversationTab({
  test,
  project,
  projectName,
  onAnnotateTurn,
  onConfirmAutomatedAnnotation,
  isConfirmingAnnotation = false,
  onShowEvaluation,
  metricsSource,
  onOverrideVerdict,
  onUndoReview,
  isUndoingReview,
}: TestDetailConversationTabProps) {
  const { status } = useSession();
  const [rootSpans, setRootSpans] = useState<SpanNode[]>([]);
  const [turnTargets, setTurnTargets] = useState<TurnTraceTarget[]>([]);
  const [spanFiles, setSpanFiles] = useState<FileResponse[][]>([]);
  const [tracesLoading, setTracesLoading] = useState(false);
  const [traceDrawerOpen, setTraceDrawerOpen] = useState(false);
  const [selectedTarget, setSelectedTarget] = useState<TurnTraceTarget | null>(
    null
  );

  // Old results only have the live test, so they show no expectations rather than today's.
  const spec = useMemo(
    () =>
      test.test_spec
        ? specOfResult(test)
        : { ...specOfResult(test), turns: [] },
    [test]
  );
  const singleExchange = !isConversationResult(test);

  // Fetch traces, trace detail, and span files in one chain.
  useEffect(() => {
    setSpanFiles([]);
    setRootSpans([]);
    setTurnTargets([]);

    if (!test.id || !isAuthenticated(status)) return;

    const load = async () => {
      setTracesLoading(true);
      try {
        const factory = new ApiClientFactory();
        const loaded = await loadConversationTurns(
          factory.getTelemetryClient(),
          { test_result_id: test.id as string }
        );
        // Only turn roots are turns, so files and trace links line up with them.
        const turnIndexes = loaded.spans.flatMap((span, i) =>
          isTurnRoot(span) ? [i] : []
        );
        const spans = turnIndexes.map(i => loaded.spans[i]);
        const targets = turnIndexes.map(i => loaded.targets[i]);

        const filesClient = factory.getFilesClient();
        const files = await Promise.all(
          spans.map(async span => {
            if (!span.id) return [] as FileResponse[];
            try {
              return await filesClient.getSpanFiles(span.id);
            } catch {
              return [] as FileResponse[];
            }
          })
        );

        setRootSpans(spans);
        setTurnTargets(targets);
        setSpanFiles(files);
      } catch {
        // Traces are optional; the stored exchange still shows
      } finally {
        setTracesLoading(false);
      }
    };

    void load();
  }, [test.id, status]);

  const conversationSummary = useMemo(() => {
    // The stored exchange keeps the full reply and an endpoint's error body, which the span cuts.
    const output = test.test_output;
    if (singleExchange && (output?.output || getEndpointFailure(output))) {
      return withExpectations(
        mergeSpanFilesIntoConversation(storedExchange(test), spanFiles),
        spec
      );
    }
    return resolveConversationSummary(test, rootSpans, spanFiles, spec);
  }, [test, rootSpans, spanFiles, spec, singleExchange]);

  const hasConversation = conversationSummary.length > 0;
  const shownAsExchange = singleExchange && conversationSummary.length === 1;

  const turnTraceMap = useMemo(() => {
    const map = new Map<number, TurnTraceTarget>();
    conversationSummary
      .filter(t => t.target_response)
      .forEach(turn => {
        const target = turnTargets[turn.turn - 1];
        if (target) map.set(turn.turn, target);
      });
    return map;
  }, [turnTargets, conversationSummary]);

  const handleResponseClick = useCallback(
    (turnNumber: number) => {
      const target = turnTraceMap.get(turnNumber);
      if (target) {
        setSelectedTarget(target);
        setTraceDrawerOpen(true);
      }
    },
    [turnTraceMap]
  );

  const turnAnnotationMap = useMemo(
    () => annotationsByTurn(test.annotation_summary),
    [test.annotation_summary]
  );

  if (tracesLoading && !hasConversation) {
    return (
      <Box
        sx={{
          p: 3,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          minHeight: 300,
        }}
      >
        <CircularProgress size={32} />
      </Box>
    );
  }

  if (!hasConversation) {
    return (
      <Box
        sx={{
          p: 3,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          minHeight: 300,
        }}
      >
        <Typography variant="body1" color="text.secondary">
          No conversation history available for this test.
        </Typography>
      </Box>
    );
  }

  return (
    <Box
      sx={{ py: 3, height: '100%', display: 'flex', flexDirection: 'column' }}
    >
      <SimulationSetup spec={spec} />
      <ConversationHistory
        disableGutters
        singleExchange={shownAsExchange}
        conversationSummary={conversationSummary}
        goalEvaluation={test.test_output?.goal_evaluation}
        metrics={test.test_metrics?.metrics}
        metricResults={test.metric_results}
        project={project}
        projectName={projectName}
        onResponseClick={
          turnTargets.length > 0 ? handleResponseClick : undefined
        }
        // One exchange is annotated as the whole result.
        onAnnotateTurn={shownAsExchange ? undefined : onAnnotateTurn}
        onConfirmAutomatedAnnotation={onConfirmAutomatedAnnotation}
        hasExistingAnnotation={!!test.last_annotation}
        annotationMatchesAutomated={test.matches_annotation === true}
        isConfirmingAnnotation={isConfirmingAnnotation}
        maxHeight="100%"
        turnAnnotationMap={turnAnnotationMap}
        resultStatus={getEffectiveTestResultStatus(test)}
        onShowEvaluation={onShowEvaluation}
        requirementName={test.test?.requirement?.name}
        metricsSource={metricsSource}
        reviewerName={test.last_annotation?.user?.name}
        onOverrideVerdict={onOverrideVerdict}
        onUndoReview={onUndoReview}
        isUndoingReview={isUndoingReview}
      />
      <TraceDrawer
        open={traceDrawerOpen}
        onClose={() => setTraceDrawerOpen(false)}
        traceId={selectedTarget?.traceId ?? null}
        projectId={selectedTarget?.projectId ?? ''}
        initialTurnIndex={selectedTarget?.rootIndex}
      />
    </Box>
  );
}
