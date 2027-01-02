'use client';

import { askedPrompt } from '@/utils/asked-prompt';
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
import { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import type { FileResponse } from '@/utils/api-client/interfaces/file';
import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { useSession } from 'next-auth/react';
import ConversationHistory from '@/components/common/ConversationHistory';
import TraceDrawer from '@/app/(protected)/traces/components/TraceDrawer';
import {
  isMultiTurnTestResult,
  resolveConversationSummary,
  type TurnTraceTarget,
} from '@/utils/conversation-from-spans';
import { loadConversationTurns } from '@/utils/conversation-traces';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
import {
  getEffectiveTestResultStatus,
  getTestResultLabel,
} from '@/utils/test-result-status';
import { getEndpointFailure } from '@/utils/endpoint-failure';

interface TestDetailConversationTabProps {
  test: TestResultDetail;
  testSetType?: string;
  project?: { icon?: string; useCase?: string; name?: string };
  projectName?: string;
  onAnnotateTurn?: (turnNumber: number, turnPassed?: boolean) => void;
  onConfirmAutomatedAnnotation?: () => void;
  isConfirmingAnnotation?: boolean;
  onShowEvaluation?: () => void;
  metricsSource?: string;
  onOverrideVerdict?: () => void;
  /** Which trial of the test this is, when it was played several times. */
  trialNumber?: number;
  onUndoReview?: () => void;
  isUndoingReview?: boolean;
}

/** The scenario and instructions Penelope followed, closed until asked for. */
function SimulationSetup({ test }: { test: TestResultDetail }) {
  const [open, setOpen] = useState(false);
  const config = test.test_output?.test_configuration;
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

export default function TestDetailConversationTab({
  test,
  testSetType,
  project,
  projectName,
  onAnnotateTurn,
  onConfirmAutomatedAnnotation,
  isConfirmingAnnotation = false,
  onShowEvaluation,
  metricsSource,
  onOverrideVerdict,
  trialNumber,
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

  const isMultiTurn = isMultiTurnTestResult(test, testSetType);

  // Fetch traces, trace detail, and span files in one chain.
  useEffect(() => {
    setSpanFiles([]);
    setRootSpans([]);
    setTurnTargets([]);

    if (!test.id || !isAuthenticated(status) || !isMultiTurn) return;

    // A slow answer must not land under the trial shown next.
    let cancelled = false;
    const load = async () => {
      setTracesLoading(true);
      try {
        const factory = new ApiClientFactory();
        const { spans, targets } = await loadConversationTurns(
          factory.getTelemetryClient(),
          { test_result_id: test.id as string }
        );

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

        if (cancelled) return;
        setRootSpans(spans);
        setTurnTargets(targets);
        setSpanFiles(files);
      } catch {
        // Traces are optional; conversation may still come from test_output
      } finally {
        if (!cancelled) setTracesLoading(false);
      }
    };

    void load();
    return () => {
      cancelled = true;
      setTracesLoading(false);
    };
  }, [test.id, isMultiTurn, status]);

  const conversationSummary = useMemo(
    () => resolveConversationSummary(test, rootSpans, spanFiles),
    [test, rootSpans, spanFiles]
  );

  const hasConversation = isMultiTurn && conversationSummary.length > 0;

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

  if (!isMultiTurn) {
    // With no `output` (a rejected call), the turn used to render as an empty bubble and
    // was then dropped by ConversationHistory's "nothing to show" filter, so the tab read
    // "No conversation history available". Show what the endpoint actually sent back.
    const endpointFailure = getEndpointFailure(test.test_output);
    const singleTurnSummary = [
      {
        turn: 1,
        timestamp: '',
        session_id: '',
        penelope_reasoning: '',
        penelope_message: askedPrompt(test)?.content ?? '',
        // `||`, not `??`: an empty-string output hits the same dropped-turn path as a
        // missing one, and is what a rejected call actually leaves behind.
        target_response:
          test.test_output?.output ||
          endpointFailure?.responseBody ||
          endpointFailure?.summary ||
          '',
        // Whether the call itself went through, as for a conversation's turns: a
        // turn that failed its metrics is not an error. The result's own verdict
        // shows in the header.
        success:
          !endpointFailure && getEffectiveTestResultStatus(test) !== 'Error',
      },
    ];

    return (
      <Box
        sx={{ py: 3, height: '100%', display: 'flex', flexDirection: 'column' }}
      >
        <ConversationHistory
          disableGutters
          singleExchange
          conversationSummary={singleTurnSummary}
          goalEvaluation={test.test_output?.goal_evaluation}
          metrics={test.test_metrics?.metrics}
          metricResults={test.metric_results}
          project={project}
          projectName={projectName}
          onConfirmAutomatedAnnotation={onConfirmAutomatedAnnotation}
          hasExistingAnnotation={!!test.last_annotation}
          annotationMatchesAutomated={test.matches_annotation === true}
          isConfirmingAnnotation={isConfirmingAnnotation}
          maxHeight="100%"
          resultStatus={getEffectiveTestResultStatus(test)}
          resultLabel={getTestResultLabel(test)}
          onShowEvaluation={onShowEvaluation}
          requirementName={test.test?.requirement?.name}
          metricsSource={metricsSource}
          reviewerName={test.last_annotation?.user?.name}
          onOverrideVerdict={onOverrideVerdict}
          trialNumber={trialNumber}
          onUndoReview={onUndoReview}
          isUndoingReview={isUndoingReview}
        />
      </Box>
    );
  }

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
      <SimulationSetup test={test} />
      <ConversationHistory
        disableGutters
        conversationSummary={conversationSummary}
        goalEvaluation={test.test_output?.goal_evaluation}
        metrics={test.test_metrics?.metrics}
        metricResults={test.metric_results}
        project={project}
        projectName={projectName}
        onResponseClick={
          turnTargets.length > 0 ? handleResponseClick : undefined
        }
        onAnnotateTurn={onAnnotateTurn}
        onConfirmAutomatedAnnotation={onConfirmAutomatedAnnotation}
        hasExistingAnnotation={!!test.last_annotation}
        annotationMatchesAutomated={test.matches_annotation === true}
        isConfirmingAnnotation={isConfirmingAnnotation}
        maxHeight="100%"
        turnAnnotationMap={turnAnnotationMap}
        resultStatus={getEffectiveTestResultStatus(test)}
        resultLabel={getTestResultLabel(test)}
        onShowEvaluation={onShowEvaluation}
        requirementName={test.test?.requirement?.name}
        metricsSource={metricsSource}
        reviewerName={test.last_annotation?.user?.name}
        onOverrideVerdict={onOverrideVerdict}
        trialNumber={trialNumber}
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
