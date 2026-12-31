'use client';

import React, { useId, useMemo, useState } from 'react';
import {
  ANNOTATION_TARGET_TYPES,
  type AnnotationSummaryEntry,
} from '@/utils/api-client/interfaces/annotation';
import {
  Box,
  Typography,
  Paper,
  Collapse,
  IconButton,
  Tooltip,
  Alert,
  AlertTitle,
  useTheme,
} from '@mui/material';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import ErrorOutlineIcon from '@mui/icons-material/ErrorOutline';
import RateReviewIcon from '@mui/icons-material/RateReview';
import {
  ERROR_KIND,
  type ConversationTurn,
  type MetricResult,
  type RunError,
  type TestResultDetail,
} from '@/utils/api-client/interfaces/test-results';
import type { MetricsSource } from '@/utils/api-client/interfaces/run-config';
import StatusChip from '@/components/common/StatusChip';
import AnnotationIndicator from '@/components/annotations/AnnotationIndicator';
import CarriedReviewIndicator from '@/components/annotations/CarriedReviewIndicator';
import { STATUS_LABEL } from '@/constants/outcomes';
import {
  endpointFailureOf,
  type EndpointFailureSummary,
} from '@/utils/endpoint-failure';
import {
  getEffectiveTestResultStatus,
  hasConflictingAnnotation,
  isPassedStatusName,
} from '@/utils/test-result-status';
import ResultCheckCard from '@/components/common/ResultCheckCard';
import {
  SectionField,
  TextContent,
  FormattedText,
  renderFormattedText,
} from '@/components/common/TestText';
import { JsonPreview } from '@/app/(protected)/endpoints/components/JsonPreview';
import { testPreviewSx } from '@/app/(protected)/endpoints/components/endpoint-styles';
import { BORDER_RADIUS, ELEVATION } from '@/styles/theme-constants';
import {
  buildResultChecks,
  ownMetricNamesOf,
  withCitationTrace,
  checksSummary,
  type ResultCheckGroup,
  type UnitCheck,
} from '@/utils/result-checks';
import TraceDrawer from '@/app/(protected)/traces/components/TraceDrawer';
import { resultGoal } from '@/utils/result-summary';
import {
  isSentTurn,
  sentMessageCount,
  turnsOfResult,
} from '@/utils/test-output';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';

interface TestDetailEvaluationTabProps {
  test: TestResultDetail;
  /** Source of metrics used in this test run */
  metricsSource?: MetricsSource | string;
  onAnnotateMetric?: (metricName: string) => void;
  /** The run's project; with it, each judged span opens in the trace drawer. */
  projectId?: string;
}

/** A judged span to open in the trace drawer. */
interface OpenSpan {
  traceId: string;
  spanId?: string;
}

const annotationVerdict = (entry?: AnnotationSummaryEntry) =>
  entry?.status?.name
    ? isPassedStatusName(entry.status.name)
      ? ('passed' as const)
      : ('failed' as const)
    : null;

function AnnotateButton({ onClick }: { onClick: () => void }) {
  const theme = useTheme();
  return (
    <Tooltip title="Annotate">
      <IconButton
        size="small"
        aria-label="Annotate"
        onClick={onClick}
        sx={{
          p: 0.5,
          color: 'text.secondary',
          '&:hover': { color: 'primary.main' },
        }}
      >
        <RateReviewIcon sx={{ fontSize: theme.spacing(2) }} />
      </IconButton>
    </Tooltip>
  );
}

/** The annotation mark plus the annotate button for one metric. */
function MetricActions({
  metric,
  annotation,
  result,
  onAnnotateMetric,
}: {
  metric: string;
  annotation?: AnnotationSummaryEntry;
  result?: MetricResult;
  onAnnotateMetric?: (metricName: string) => void;
}) {
  const overruled = !!result?.override;
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
      {!annotation && result?.override?.carried_from && (
        <CarriedReviewIndicator
          override={result.override}
          verdict={result.is_successful}
        />
      )}
      {annotation && (
        <AnnotationIndicator
          verdict={annotationVerdict(annotation)}
          hasConflict={overruled}
          annotator={annotation.user?.name}
          comment={annotation.comments}
        />
      )}
      {onAnnotateMetric && (
        <AnnotateButton onClick={() => onAnnotateMetric(metric)} />
      )}
    </Box>
  );
}

/** The judge's overall reasoning, which mostly restates the criteria, so it starts closed. */
function Reasoning({ reason }: { reason: string }) {
  const [open, setOpen] = useState(false);
  return (
    <Box sx={{ px: 2.25, py: 1, borderTop: 1, borderColor: 'divider' }}>
      <Box
        component="button"
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        sx={{
          display: 'flex',
          alignItems: 'center',
          gap: 0.5,
          p: 0,
          border: 'none',
          bgcolor: 'transparent',
          cursor: 'pointer',
          color: 'text.secondary',
          font: 'inherit',
        }}
      >
        <Typography variant="body2" fontWeight={500}>
          Reasoning
        </Typography>
        <ExpandMoreIcon
          fontSize="small"
          sx={{ transform: open ? 'rotate(180deg)' : 'none' }}
        />
      </Box>
      <Collapse in={open} timeout="auto" unmountOnExit>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
          {reason}
        </Typography>
      </Collapse>
    </Box>
  );
}

interface CheckGroupCardProps {
  group: ResultCheckGroup;
  test: TestResultDetail;
  turnCount?: number;
  annotations: Map<string, AnnotationSummaryEntry>;
  onAnnotateMetric?: (metricName: string) => void;
  onOpenUnit?: (unit: UnitCheck) => void;
  canOpenUnit?: (unit: UnitCheck) => boolean;
}

/** What a group's checks were read from: the test's goal and restrictions, or the requirement. */
function groupIntro(
  group: ResultCheckGroup,
  test: TestResultDetail
): React.ReactNode {
  if (group.key === 'test') {
    const { goal, restrictions } = resultGoal(test);
    if (!goal && !restrictions) return null;
    return (
      <>
        {goal && (
          <SectionField label="Goal">
            <TextContent text={goal} />
          </SectionField>
        )}
        {restrictions && (
          <SectionField label="Restrictions">
            <FormattedText text={restrictions} sentences />
          </SectionField>
        )}
      </>
    );
  }
  const requirement = test.test?.requirement;
  if (!requirement?.description || !group.title.startsWith('Requirement:')) {
    return null;
  }
  return (
    <Typography variant="body2" color="text.secondary">
      {requirement.description}
    </Typography>
  );
}

interface TurnBasis {
  turn: number;
  expectedResponse?: string | null;
  expectedContext: string[];
  contextItems: string[];
  metadata?: Record<string, unknown> | null;
}

/** What a turn's reply was judged against, or null when it carries none of it. */
function basisOf(turn: ConversationTurn): TurnBasis | null {
  const expectedResponse = turn.expected?.response;
  const expectedContext = turn.expected?.context ?? [];
  const contextItems = (turn.context ?? [])
    .map(item => (typeof item === 'string' ? item : JSON.stringify(item)))
    .filter(item => item.trim());
  const metadata =
    turn.metadata && Object.keys(turn.metadata).length > 0
      ? turn.metadata
      : null;
  if (
    !expectedResponse &&
    !expectedContext.length &&
    !contextItems.length &&
    !metadata
  ) {
    return null;
  }
  return {
    turn: turn.turn,
    expectedResponse,
    expectedContext,
    contextItems,
    metadata,
  };
}

function TurnJudgedAgainst({ basis }: { basis: TurnBasis }) {
  const { turn, expectedResponse, expectedContext, contextItems, metadata } =
    basis;
  const headingId = useId();
  return (
    <Box
      component="section"
      aria-labelledby={headingId}
      sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}
    >
      <Typography
        id={headingId}
        variant="subtitle2"
        component="h4"
        fontWeight={600}
      >
        {`Turn ${turn}`}
      </Typography>
      {expectedResponse && (
        <SectionField label={SPEC_COPY.EXPECTED_RESPONSE}>
          <TextContent text={expectedResponse} />
        </SectionField>
      )}
      {expectedContext.length > 0 && (
        <SectionField label={SPEC_COPY.CONTEXT}>
          {renderFormattedText(expectedContext.map(c => `- ${c}`).join('\n'))}
        </SectionField>
      )}
      {contextItems.length > 0 && (
        <SectionField label={`Context (${contextItems.length})`}>
          {renderFormattedText(contextItems.map(c => `- ${c}`).join('\n'))}
        </SectionField>
      )}
      {metadata && (
        <SectionField label="Metadata">
          <Box
            component="pre"
            sx={{ ...testPreviewSx, minHeight: 'unset', m: 0 }}
          >
            <JsonPreview value={metadata} />
          </Box>
        </SectionField>
      )}
    </Box>
  );
}

/** Each sent turn's expected response, context and metadata, which its reply was judged against. */
function JudgedAgainst({ test }: { test: TestResultDetail }) {
  const bases = turnsOfResult(test)
    .filter(isSentTurn)
    .flatMap(turn => basisOf(turn) ?? []);
  if (bases.length === 0) return null;
  return (
    <Paper
      variant="outlined"
      sx={{
        display: 'flex',
        flexDirection: 'column',
        gap: 2,
        px: 2.25,
        py: 1.75,
        borderRadius: BORDER_RADIUS.md,
        borderColor: 'divider',
        boxShadow: ELEVATION.xs,
      }}
    >
      <Typography variant="subtitle1" component="h3" fontWeight={600}>
        Judged against
      </Typography>
      {bases.map(basis => (
        <TurnJudgedAgainst key={basis.turn} basis={basis} />
      ))}
    </Paper>
  );
}

function CheckGroupCard({
  group,
  test,
  turnCount,
  annotations,
  onAnnotateMetric,
  onOpenUnit,
  canOpenUnit,
}: CheckGroupCardProps) {
  const groupMetric = group.metric
    ? test.test_metrics?.metrics?.[group.metric]
    : undefined;
  // The goal's reasoning shows when its criteria, which carry no result of their own, stand in for it.
  const showReasoning =
    !!groupMetric?.reason &&
    group.checks.every(c => c.metric !== group.metric || !c.result);

  return (
    <ResultCheckCard
      group={group}
      turnCount={turnCount}
      intro={groupIntro(group, test)}
      onOpenUnit={onOpenUnit}
      canOpenUnit={canOpenUnit}
      headerActions={
        group.metric && (
          <MetricActions
            metric={group.metric}
            annotation={annotations.get(group.metric)}
            result={groupMetric}
            onAnnotateMetric={onAnnotateMetric}
          />
        )
      }
      rowActions={check =>
        check.metric === group.metric ? undefined : (
          <MetricActions
            metric={check.metric}
            annotation={annotations.get(check.metric)}
            result={check.result}
            onAnnotateMetric={onAnnotateMetric}
          />
        )
      }
      footer={
        showReasoning &&
        groupMetric && <Reasoning reason={groupMetric.reason} />
      }
    />
  );
}

/** Why an Error result has no score, or null when its checks should show. */
function notScoredText(
  runError: RunError | null | undefined,
  endpointFailure: EndpointFailureSummary | null,
  groups: ResultCheckGroup[]
): { title: string; body: string; detail?: string } | null {
  // Penelope stopped before the conversation finished, so the backend left it unscored.
  if (runError?.kind === ERROR_KIND.SIMULATION) {
    return {
      title: 'Not scored: the conversation was stopped before it finished',
      body: 'Only part of the planned conversation took place, so no verdict was recorded. See the Conversation tab for the turns that did run.',
      detail: runError.message,
    };
  }
  // A "0 of 0 checks passed" line would read as a real score, not the absence of one.
  if (groups.length > 0) return null;
  if (endpointFailure) {
    return {
      title:
        endpointFailure.statusCode !== undefined
          ? `Not scored: target endpoint returned HTTP ${endpointFailure.statusCode}`
          : 'Not scored: target endpoint did not return a response',
      body: 'No metrics were evaluated, because there was no response to evaluate them against. See the Conversation tab for what the endpoint returned.',
    };
  }
  // Not run, or the run or its judging failed.
  return runError ? { title: 'Not scored', body: runError.message } : null;
}

function NotScored({
  title,
  body,
  detail,
}: {
  title: string;
  body: string;
  detail?: string;
}) {
  return (
    <Box sx={{ p: 3 }}>
      <Alert severity="warning" icon={<ErrorOutlineIcon />}>
        <AlertTitle>{title}</AlertTitle>
        <Typography variant="body2" sx={detail ? { mb: 1 } : undefined}>
          {body}
        </Typography>
        {detail && (
          <Typography variant="body2" color="text.secondary">
            {detail}
          </Typography>
        )}
      </Alert>
    </Box>
  );
}

export default function TestDetailEvaluationTab({
  test,
  metricsSource,
  onAnnotateMetric,
  projectId,
}: TestDetailEvaluationTabProps) {
  const [openSpan, setOpenSpan] = useState<OpenSpan | null>(null);
  // A unit stored without its trace sits in its turn's trace. With one sent turn that is
  // the result's own; with more, the result's trace may be another turn's, so none is guessed.
  const sentTurns = sentMessageCount(test.test_output);
  const ownTrace = sentTurns <= 1 ? test.trace_id : undefined;
  const traceOf = (unit: UnitCheck) => unit.traceId ?? ownTrace ?? undefined;
  const canOpenUnit = (unit: UnitCheck) => !!traceOf(unit);
  const handleOpenUnit = projectId
    ? (unit: UnitCheck) => {
        const traceId = traceOf(unit);
        if (traceId) setOpenSpan({ traceId, spanId: unit.spanId });
      }
    : undefined;

  const groups = useMemo(
    () =>
      withCitationTrace(
        buildResultChecks({
          metrics: test.test_metrics?.metrics,
          requirementName: test.test?.requirement?.name,
          metricsSource,
          ownMetricNames: ownMetricNamesOf(test),
        }),
        test.trace_id
      ),
    [test, metricsSource]
  );

  // The sent turns shown in the conversation view, so "All turns" means those.
  const turnCount = sentTurns || undefined;

  // metric name -> the annotation on that metric. The summary is already
  // reduced to the newest per target, so there is no comparison to make.
  const metricAnnotations = useMemo(() => {
    const map = new Map<string, AnnotationSummaryEntry>();
    for (const entry of Object.values(test.annotation_summary ?? {})) {
      if (
        entry.target_type === ANNOTATION_TARGET_TYPES.METRIC &&
        entry.reference
      ) {
        map.set(entry.reference, entry);
      }
    }
    return map;
  }, [test.annotation_summary]);

  const status = getEffectiveTestResultStatus(test);
  const runError = test.test_output?.error;
  const endpointFailure = endpointFailureOf(test.test_output);

  const notScored =
    status === 'Error' && notScoredText(runError, endpointFailure, groups);
  if (notScored) return <NotScored {...notScored} />;

  return (
    <Box sx={{ p: 3, display: 'flex', flexDirection: 'column', gap: 2 }}>
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          gap: 1.5,
          flexWrap: 'wrap',
        }}
      >
        <StatusChip
          status={status}
          label={STATUS_LABEL[status]}
          size="small"
          variant="filled"
        />
        <Typography variant="body2" color="text.secondary">
          {checksSummary(groups)}
        </Typography>
        {test.last_annotation && (
          <AnnotationIndicator
            verdict={annotationVerdict(test.last_annotation)}
            hasConflict={hasConflictingAnnotation(test)}
            annotator={test.last_annotation.user?.name}
            comment={test.last_annotation.comments}
          />
        )}
      </Box>

      {groups.length === 0 ? (
        <Typography variant="body2" color="text.secondary">
          No checks were recorded for this test.
        </Typography>
      ) : (
        groups.map(group => (
          <CheckGroupCard
            key={group.key}
            group={group}
            test={test}
            turnCount={turnCount}
            annotations={metricAnnotations}
            onAnnotateMetric={onAnnotateMetric}
            onOpenUnit={handleOpenUnit}
            canOpenUnit={canOpenUnit}
          />
        ))
      )}
      {/* After the verdicts, which are what the reader opened the tab for. */}
      <JudgedAgainst test={test} />
      {projectId && (
        <TraceDrawer
          open={openSpan !== null}
          onClose={() => setOpenSpan(null)}
          traceId={openSpan?.traceId ?? null}
          projectId={projectId}
          initialSpanId={openSpan?.spanId}
        />
      )}
    </Box>
  );
}
