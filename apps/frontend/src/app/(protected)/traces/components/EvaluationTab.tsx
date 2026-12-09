'use client';

import { useId, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import {
  Alert,
  Box,
  CircularProgress,
  IconButton,
  Tooltip,
  Typography,
} from '@mui/material';
import { format } from 'date-fns';
import { RateReviewIcon } from '@/components/icons';
import AnnotationIndicator from '@/components/annotations/AnnotationIndicator';
import { annotationsByMetric } from '@/components/annotations/annotation-summary';
import { DeletedEntityAlert } from '@/components/common/DeletedEntityAlert';
import type { MentionOption } from '@/components/common/MentionTextInput';
import {
  ANNOTATION_TARGET_TYPES,
  type AnnotationSummaryEntry,
} from '@/utils/api-client/interfaces/annotation';
import {
  TRACE_METRICS_SKIPPED,
  TRACE_METRICS_STATUS,
  type SpanNode,
  type TraceDetailResponse,
  type TraceMetricsStatus,
} from '@/utils/api-client/interfaces/telemetry';
import type {
  MetricResult,
  TestResultDetail,
} from '@/utils/api-client/interfaces/test-results';
import type { TestResultStatus } from '@/constants/outcomes';
import {
  buildResultChecks,
  checksSummary,
  metricChecks,
  ownMetricNamesOf,
  type ResultCheck,
  type ResultCheckGroup,
  type UnitCheck,
} from '@/utils/result-checks';
import { useMetricTargetText } from '@/hooks/useLookups';
import { firstRootOf, sentTurnCount } from '@/utils/conversation-from-spans';
import { FACET_LABELS } from '@/constants/test-facets';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';
import { specOfResult } from '@/utils/api-client/test-spec-api';
import { resultAsk, resultFacet, resultGoal } from '@/utils/result-summary';
import {
  getEffectiveTestResultStatus,
  isPassedStatusName,
} from '@/utils/test-result-status';
import CheckSection, { SectionText } from '@/components/common/CheckSection';
import EvaluationVerdict from './EvaluationVerdict';
import SpanMetricResults, { spanResultGroups } from './SpanMetricResults';
import SpanCitations from './SpanCitations';
import TraceAnnotationsTab from './TraceAnnotationsTab';
import { automatedVerdictFor } from './trace-verdict';
import { useTraceTestResult } from './useTraceTestResult';
import Button from '@mui/material/Button';
import RuleIcon from '@mui/icons-material/Rule';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import { TARGET_BUTTON_SX } from '@/app/(protected)/metrics/components/target-button-sx';
import EvaluateSpansPanel from '@/app/(protected)/traces/components/EvaluateSpansPanel';

interface EvaluationTabProps {
  span: SpanNode;
  trace: TraceDetailResponse;
  isConversationTrace: boolean;
  selectedTurnNumber: number | null;
  traceMetricsStatus: TraceMetricsStatus | null;
  onAnnotateMetric?: (metricName: string) => void;
  onAnnotateTrace?: () => void;
  onAnnotateTurn?: (turnNumber: number, turnPassed?: boolean) => void;
  onTraceUpdated: () => void;
  mentionableMetrics: MentionOption[];
  mentionableTurns: MentionOption[];
  /** Selects another span of this trace: one a unit row or a heading points at. */
  onSpanSelect?: (span: SpanNode) => void;
}

/** A span of the trace by its id, or undefined when the trace doesn't hold it. */
function findSpan(roots: SpanNode[], spanId: string): SpanNode | undefined {
  for (const span of roots) {
    if (span.span_id === spanId) return span;
    const found = findSpan(span.children ?? [], spanId);
    if (found) return found;
  }
  return undefined;
}

/** A span's own metrics as check rows, so they read like the test's. */
function spanChecks(metrics: Record<string, MetricResult>): ResultCheck[] {
  return metricChecks(metrics).map(check => ({
    ...check,
    reason: check.reason ?? '',
    relevantTurns: [],
  }));
}

function metricAnnotationsOf(
  summary: Record<string, AnnotationSummaryEntry> | undefined
): Map<string, AnnotationSummaryEntry> {
  const map = new Map<string, AnnotationSummaryEntry>();
  for (const entry of Object.values(summary ?? {})) {
    if (
      entry.target_type === ANNOTATION_TARGET_TYPES.METRIC &&
      entry.reference
    ) {
      map.set(entry.reference, entry);
    }
  }
  return map;
}

function Marker({
  annotation,
  overruled,
}: {
  annotation?: AnnotationSummaryEntry;
  overruled: boolean;
}) {
  if (!annotation) return null;
  return (
    <AnnotationIndicator
      verdict={
        annotation.status?.name
          ? isPassedStatusName(annotation.status.name)
            ? 'passed'
            : 'failed'
          : null
      }
      hasConflict={overruled}
      annotator={annotation.user?.name}
      comment={annotation.comments}
    />
  );
}

function AnnotateButton({
  label,
  onClick,
}: {
  label: string;
  onClick: () => void;
}) {
  return (
    <Tooltip title={label}>
      <IconButton
        size="small"
        aria-label={label}
        onClick={onClick}
        sx={{
          p: 0.25,
          color: 'primary.main',
          '&:hover': { color: 'primary.dark' },
        }}
      >
        <RateReviewIcon sx={{ fontSize: theme => theme.spacing(2) }} />
      </IconButton>
    </Tooltip>
  );
}

/** What the test's checks were read from: its goal and restrictions, or the requirement. */
function groupIntro(group: ResultCheckGroup, test: TestResultDetail) {
  if (group.key === 'test') {
    const { goal, restrictions } = resultGoal(test);
    const prompt = resultAsk(test).text;
    if (!goal && !restrictions && !prompt) return null;
    return (
      <>
        {goal && <SectionText label="Goal">{goal}</SectionText>}
        {restrictions && (
          <SectionText label="Restrictions">{restrictions}</SectionText>
        )}
        {!goal && prompt && <SectionText label="Prompt">{prompt}</SectionText>}
      </>
    );
  }
  return null;
}

/** "Simulated · 6 of 10 turns · Oct 20, 2:15 PM", from the test as it ran. */
function testMeta(test: TestResultDetail): string {
  const spec = specOfResult(test);
  const parts = [FACET_LABELS[resultFacet(test)]];
  const used = test.test_output?.turns_used;
  const max = spec.simulation?.max_turns;
  if (used) {
    parts.push(
      max ? SPEC_COPY.TURNS_OF(used, max) : SPEC_COPY.TURN_COUNT(used)
    );
  } else if (spec.turns.length) {
    parts.push(SPEC_COPY.TURN_COUNT(spec.turns.length));
  }
  if (test.created_at) parts.push(format(new Date(test.created_at), 'PPp'));
  return parts.join(' · ');
}

/**
 * Laid out like the test run's Evaluation tab, but flat: the result and its
 * tally, the test's checks, the span's own metrics, then the annotations.
 */
export default function EvaluationTab({
  span,
  trace,
  isConversationTrace,
  selectedTurnNumber,
  traceMetricsStatus,
  onAnnotateMetric,
  onAnnotateTrace,
  onAnnotateTurn,
  onTraceUpdated,
  mentionableMetrics,
  mentionableTurns,
  onSpanSelect,
}: EvaluationTabProps) {
  const { testResult, loading, error, deleted } = useTraceTestResult(trace);
  const { targetHints } = useMetricTargetText();
  const canReadMetrics = useCan(Capability.Metric.READ);
  // "Evaluate spans like this", for the span it was opened on.
  const [evaluating, setEvaluating] = useState<string | null>(null);
  const evaluateButtonRef = useRef<HTMLButtonElement>(null);
  const evaluatePanelId = useId();
  // A unit opens in place when its span is in this trace; units of other traces (another
  // turn's) and units stored without a trace get no link.
  const unitSpan = (unit: UnitCheck) =>
    (unit.traceId ?? (unit.cited ? trace.trace_id : undefined)) ===
      trace.trace_id && unit.spanId
      ? findSpan(trace.root_spans, unit.spanId)
      : undefined;
  const openUnit = onSpanSelect
    ? (unit: UnitCheck) => {
        const target = unitSpan(unit);
        if (target) onSpanSelect(target);
      }
    : undefined;

  const testGroups = useMemo(
    () =>
      testResult
        ? buildResultChecks({
            metrics: testResult.test_metrics?.metrics,
            goalEvaluation: testResult.test_output?.goal_evaluation,
            requirementName: testResult.test?.requirement?.name,
            ownMetricNames: ownMetricNamesOf(testResult),
          })
        : [],
    [testResult]
  );

  // The sent turns shown in the conversation view, so turn tags match those.
  const turnCount = useMemo(
    () =>
      testResult
        ? sentTurnCount(
            testResult.test_output?.conversation_summary ?? [],
            specOfResult(testResult)
          ) || undefined
        : undefined,
    [testResult]
  );

  const traceMetrics = span.trace_metrics;
  const turnChecks = spanChecks(traceMetrics?.turn_metrics?.metrics ?? {});
  // Conversation results belong to the trace and show on its first root only.
  const conversationChecks =
    isConversationTrace &&
    firstRootOf(trace.root_spans)?.span_id === span.span_id
      ? spanChecks(traceMetrics?.conversation_metrics?.metrics ?? {})
      : [];
  const hasUnitResults = spanResultGroups(span).length > 0;

  const testAnnotations = useMemo(
    () => metricAnnotationsOf(testResult?.annotation_summary),
    [testResult?.annotation_summary]
  );
  const spanAnnotations = useMemo(
    () => annotationsByMetric(span.annotation_summary),
    [span.annotation_summary]
  );

  const spanVerdict = automatedVerdictFor(span, trace.root_spans);
  const status: TestResultStatus | null = testResult
    ? getEffectiveTestResultStatus(testResult)
    : (spanVerdict?.status ?? null);
  const allChecks: ResultCheckGroup[] = [
    ...testGroups,
    {
      key: 'metrics',
      title: '',
      checks: [...turnChecks, ...conversationChecks],
    },
  ];
  const hasChecks = allChecks.some(g => g.checks.length > 0);

  const metricCount =
    allChecks.reduce((n, g) => n + g.checks.length, 0) +
    spanResultGroups(span).reduce((n, g) => n + g.results.length, 0);
  const panelOpen = !!span.id && evaluating === span.id;
  // A text button, as the target section's: a rarely used action stays small.
  const evaluateButton = canReadMetrics && span.id && (
    <Button
      ref={evaluateButtonRef}
      size="small"
      startIcon={<RuleIcon />}
      aria-expanded={panelOpen}
      aria-controls={panelOpen ? evaluatePanelId : undefined}
      onClick={() =>
        setEvaluating(open => (open === span.id ? null : (span.id ?? null)))
      }
      data-testid="evaluate-spans-button"
      sx={{ ...TARGET_BUTTON_SX, flexShrink: 0 }}
    >
      Evaluate spans like this
    </Button>
  );
  const evaluatePanel = panelOpen && (
    <EvaluateSpansPanel
      key={span.id}
      id={evaluatePanelId}
      span={span}
      onClose={() => {
        setEvaluating(null);
        evaluateButtonRef.current?.focus();
      }}
    />
  );
  const isEmpty = !loading && !hasChecks && !hasUnitResults;

  const turnPassed =
    turnChecks.length > 0 ? turnChecks.every(c => c.passed) : undefined;

  const spanMetricActions = (check: ResultCheck) => (
    <>
      <Marker
        annotation={spanAnnotations.get(check.metric)}
        overruled={!!check.result?.override}
      />
      {onAnnotateMetric && (
        <AnnotateButton
          label={`Annotate ${check.metric}`}
          onClick={() => onAnnotateMetric(check.metric)}
        />
      )}
    </>
  );

  return (
    <Box
      sx={{
        px: 2,
        py: 1.5,
        display: 'flex',
        flexDirection: 'column',
        gap: 2,
      }}
    >
      <Box>
        <EvaluationVerdict
          span={span}
          status={status}
          summary={hasChecks ? checksSummary(allChecks) : null}
          onAnnotate={onAnnotateTrace}
          onChanged={onTraceUpdated}
        />
        {testResult && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: 0.75 }}>
            <Typography variant="caption" color="text.secondary">
              {testMeta(testResult)}
            </Typography>
            {trace.test && (
              <Typography
                variant="caption"
                component={Link}
                href={`/tests/${trace.test.id}`}
                target="_blank"
                sx={{
                  color: 'primary.main',
                  textDecoration: 'none',
                  '&:hover': { textDecoration: 'underline' },
                }}
              >
                Open test
              </Typography>
            )}
          </Box>
        )}
      </Box>

      {traceMetricsStatus === TRACE_METRICS_SKIPPED && (
        <Alert severity="info" sx={{ py: 0 }}>
          Not evaluated: your organization reached its model token limit for
          this period.
        </Alert>
      )}
      {traceMetricsStatus === TRACE_METRICS_STATUS.ERROR && (
        <Alert severity="error" sx={{ py: 0 }}>
          Metric evaluation errored for this trace; results may be incomplete.
        </Alert>
      )}
      {error && (
        <Alert severity="error" sx={{ py: 0 }}>
          {error}
        </Alert>
      )}
      {deleted && <DeletedEntityAlert entityData={deleted} />}
      {loading && <CircularProgress size={20} />}

      {!loading && !isEmpty && (
        <Box
          data-testid="evaluation-metrics-header"
          sx={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: 1,
          }}
        >
          <Typography variant="body2" sx={{ fontWeight: 'medium' }}>
            Metrics on this span ({metricCount})
          </Typography>
          {evaluateButton}
        </Box>
      )}
      {isEmpty && (
        <Box
          data-testid="evaluation-empty"
          sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}
        >
          <Typography variant="body2" color="text.secondary">
            No checks were recorded for this span.
          </Typography>
          {evaluateButton && <Box>{evaluateButton}</Box>}
        </Box>
      )}
      {/* One place for both states, so a reload doesn't remount it and lose its ticks. */}
      {evaluatePanel}

      {testResult &&
        testGroups.map(group => (
          <CheckSection
            key={group.key + group.title}
            title={group.title}
            titleHint={
              group.title.startsWith('Requirement:')
                ? testResult.test?.requirement?.description
                : undefined
            }
            checks={group.checks}
            turnCount={turnCount}
            onOpenUnit={openUnit}
            canOpenUnit={unit => !!unitSpan(unit)}
            intro={groupIntro(group, testResult)}
            headerActions={
              group.metric && (
                <Marker
                  annotation={testAnnotations.get(group.metric)}
                  overruled={
                    !!testResult.test_metrics?.metrics?.[group.metric]?.override
                  }
                />
              )
            }
            rowActions={check =>
              check.metric === group.metric ? undefined : (
                <Marker
                  annotation={testAnnotations.get(check.metric)}
                  overruled={!!check.result?.override}
                />
              )
            }
          />
        ))}

      {turnChecks.length > 0 && (
        <CheckSection
          title={
            isConversationTrace && selectedTurnNumber != null
              ? `Turn ${selectedTurnNumber} metrics`
              : 'Span metrics'
          }
          checks={turnChecks}
          onOpenUnit={openUnit}
          canOpenUnit={unit => !!unitSpan(unit)}
          headerActions={
            isConversationTrace &&
            selectedTurnNumber != null &&
            onAnnotateTurn && (
              <AnnotateButton
                label={`Annotate turn ${selectedTurnNumber}`}
                onClick={() => onAnnotateTurn(selectedTurnNumber, turnPassed)}
              />
            )
          }
          rowActions={spanMetricActions}
        />
      )}

      {conversationChecks.length > 0 && (
        <CheckSection
          title="Conversation metrics"
          checks={conversationChecks}
          onOpenUnit={openUnit}
          canOpenUnit={unit => !!unitSpan(unit)}
          rowActions={spanMetricActions}
        />
      )}

      <SpanMetricResults
        span={span}
        targetHints={targetHints}
        onSelectSpan={onSpanSelect}
      />
      <SpanCitations citations={trace.span_citations?.[span.span_id]} />

      <Box
        component="section"
        sx={{ borderTop: 1, borderColor: 'divider', pt: 1 }}
      >
        <TraceAnnotationsTab
          selectedSpan={span}
          trace={trace}
          onTraceUpdated={onTraceUpdated}
          mentionableMetrics={mentionableMetrics}
          mentionableTurns={mentionableTurns}
          compact
        />
      </Box>
    </Box>
  );
}
