import { askedPrompt } from '@/utils/asked-prompt';
import {
  TestResultDetail,
  MetricResult,
} from '@/utils/api-client/interfaces/test-results';
import {
  getTestEvaluationSummary,
  getEffectiveTestResultStatus,
  getTestResultLabel,
  isPassedStatusName,
} from '@/utils/test-result-status';
import {
  automatedMetrics,
  automatedStatusOf,
  automatedVerdicts,
  NOT_APPLICABLE_LABEL,
  type TestResultStatus,
} from '@/constants/outcomes';
import { getEndpointFailure } from '@/utils/endpoint-failure';
import { getLatestPartAnnotationForResult } from './result-annotations';

export type TestResultDisplayStatus = {
  passed: boolean;
  label: string;
  count: string;
  isOverruled: boolean;
  hasConflict: boolean;
  /** What the metrics said before any person; null when none had anything to judge. */
  automatedStatus?: TestResultStatus | null;
  hasExecutionError: boolean;
  /** Every metric was not applicable: no verdict to show, and nothing failed. */
  notApplicable?: boolean;
  errorReason?: string;
  annotationData?: {
    annotator: string;
    comments: string;
    updated_at?: string;
    newStatus: 'passed' | 'failed';
  };
};

/** Only an automated pass or fail can be disagreed with. */
function contradicts(
  annotationPassed: boolean,
  automated: TestResultStatus | null
): boolean {
  return annotationPassed ? automated === 'Fail' : automated === 'Pass';
}

function truncateText(text: string, maxLength: number) {
  if (text.length <= maxLength) return text;
  return `${text.substring(0, maxLength)}...`;
}

/** The question a result was asked. */
export function getPromptContent(
  test: TestResultDetail,
  prompts: Record<string, { content: string }>
): string | undefined {
  return (
    (test.prompt_id && prompts[test.prompt_id]?.content) ||
    askedPrompt(test)?.content
  );
}

export function getGoalContent(
  test: TestResultDetail,
  prompts: Record<string, { content: string; name?: string }>,
  isMultiTurn: boolean
): string {
  if (isMultiTurn) {
    return test.test_output?.test_configuration?.goal || 'N/A';
  }
  return getPromptContent(test, prompts) || 'N/A';
}

export function getEvaluationContent(test: TestResultDetail): string {
  return getTestEvaluationSummary(test) || '—';
}

export function getFailedMetricNames(test: TestResultDetail): string[] {
  const metrics = automatedMetrics(test.test_metrics?.metrics);
  return Object.entries(metrics)
    .filter(([_, metric]) => metric.is_successful === false)
    .map(([name]) => name);
}

/** Who gave the verdict shown, and whether it changed what the metrics said. */
export function annotationTitle(
  { hasConflict, automatedStatus }: TestResultDisplayStatus,
  { newStatus, annotator }: { newStatus: string; annotator: string }
): string {
  const verdict = newStatus === 'passed' ? 'Pass' : 'Fail';
  if (hasConflict) return `Changed to ${verdict} by ${annotator}`;
  return automatedStatus === 'Pass' || automatedStatus === 'Fail'
    ? `Confirmed by ${annotator}`
    : `Set to ${verdict} by ${annotator}`;
}

export function getTestResultDisplayStatus(
  test: TestResultDetail,
  isMultiTurn: boolean
): TestResultDisplayStatus {
  if (isMultiTurn && test.test_output?.goal_evaluation) {
    const allMetrics = automatedMetrics(test.test_metrics?.metrics);
    const allMetricValues = Object.values(allMetrics);
    const hasTestMetrics = allMetricValues.length > 0;

    const totalCriteria = hasTestMetrics
      ? allMetricValues.length
      : test.test_output.goal_evaluation.criteria_evaluations?.length || 0;
    const metCriteria = hasTestMetrics
      ? allMetricValues.filter((m: MetricResult) => m.is_successful).length
      : test.test_output.goal_evaluation.criteria_evaluations?.filter(
          c => c.met
        )?.length || 0;

    const automatedStatus = hasTestMetrics
      ? automatedStatusOf(test.test_metrics?.metrics)
      : test.test_output.goal_evaluation.all_criteria_met === true
        ? 'Pass'
        : 'Fail';
    const lastAnnotation = test.last_annotation;

    if (lastAnnotation && lastAnnotation.status?.name) {
      const annotationPassed = isPassedStatusName(lastAnnotation.status.name);
      const hasConflict = contradicts(annotationPassed, automatedStatus);

      return {
        passed: getEffectiveTestResultStatus(test) === 'Pass',
        label: getTestResultLabel(test),
        count: `${metCriteria}/${totalCriteria}`,
        isOverruled: true,
        hasConflict,
        automatedStatus,
        hasExecutionError: false,
        annotationData: {
          annotator: lastAnnotation.user?.name || 'Unknown',
          comments: lastAnnotation.comments ?? '',
          updated_at: lastAnnotation.updated_at,
          newStatus: annotationPassed ? 'passed' : 'failed',
        },
      };
    }

    // test_output.status is a legacy per-run marker; it decides only whether
    // to show the execution-error affordance and its reason. The outcome
    // itself always comes from the backend, so this can no longer contradict
    // the chip shown elsewhere.
    const status = getEffectiveTestResultStatus(test);
    if (status === 'Error' || test.test_output.status === 'error') {
      return {
        passed: false,
        label: getTestResultLabel(test),
        count: `${metCriteria}/${totalCriteria}`,
        isOverruled: false,
        hasConflict: false,
        hasExecutionError: true,
        errorReason:
          test.test_output.goal_evaluation?.reason ||
          'Test execution encountered an error',
      };
    }

    // No entity-level annotation, but a metric or turn one may still exist.
    const latestPartAnnotation = getLatestPartAnnotationForResult(test);
    if (latestPartAnnotation?.status?.name) {
      const annotationPassed = isPassedStatusName(
        latestPartAnnotation.status.name
      );

      return {
        passed: getEffectiveTestResultStatus(test) === 'Pass',
        label: getTestResultLabel(test),
        count: `${metCriteria}/${totalCriteria}`,
        isOverruled: true,
        hasConflict: false,
        automatedStatus,
        hasExecutionError: false,
        annotationData: {
          annotator: latestPartAnnotation.user?.name || 'Unknown',
          comments: latestPartAnnotation.comments ?? '',
          updated_at: latestPartAnnotation.updated_at,
          newStatus: annotationPassed ? 'passed' : 'failed',
        },
      };
    }

    return {
      passed: getEffectiveTestResultStatus(test) === 'Pass',
      label: getTestResultLabel(test),
      count: `${metCriteria}/${totalCriteria}`,
      isOverruled: false,
      hasConflict: false,
      automatedStatus,
      hasExecutionError: false,
    };
  }

  const allMetrics = test.test_metrics?.metrics || {};
  const verdicts = automatedVerdicts(allMetrics);
  const totalMetrics = verdicts.length;
  // Pre-annotation values: `automatedStatus` below is the automated baseline the
  // conflict indicator compares the human verdict against, so a metric an
  // annotation already flipped must not move it.
  const passedMetrics = verdicts.filter(Boolean).length;
  const hasExecutionError =
    !test.test_metrics || Object.keys(allMetrics).length === 0;

  if (hasExecutionError) {
    return {
      passed: false,
      label: 'Error',
      count: '0/0',
      isOverruled: false,
      hasConflict: false,
      hasExecutionError: true,
      errorReason:
        'No metrics to evaluate. Ensure the requirement has metrics configured.',
    };
  }

  const automatedStatus = automatedStatusOf(allMetrics);
  const lastAnnotation = test.last_annotation;
  const latestPartAnnotation = getLatestPartAnnotationForResult(test);

  if (
    !automatedStatus &&
    !lastAnnotation?.status?.name &&
    !latestPartAnnotation?.status?.name &&
    getEffectiveTestResultStatus(test) !== 'Error'
  ) {
    return {
      passed: false,
      label: NOT_APPLICABLE_LABEL,
      count: '0/0',
      isOverruled: false,
      hasConflict: false,
      hasExecutionError: false,
      notApplicable: true,
    };
  }

  if (lastAnnotation && lastAnnotation.status?.name) {
    const annotationPassed = isPassedStatusName(lastAnnotation.status.name);
    const hasConflict = contradicts(annotationPassed, automatedStatus);

    return {
      passed: getEffectiveTestResultStatus(test) === 'Pass',
      label: getTestResultLabel(test),
      count: `${passedMetrics}/${totalMetrics}`,
      isOverruled: true,
      hasConflict,
      automatedStatus,
      hasExecutionError: false,
      annotationData: {
        annotator: lastAnnotation.user?.name || 'Unknown',
        comments: lastAnnotation.comments ?? '',
        updated_at: lastAnnotation.updated_at,
        newStatus: annotationPassed ? 'passed' : 'failed',
      },
    };
  }

  // No entity-level annotation, but a metric or turn one may still exist
  // (e.g. an @mention annotation left on a specific metric). last_annotation only
  // tracks entity-level annotations, so without this the "Annotation" column
  // would read as unannotated even though the test has been annotated.
  if (latestPartAnnotation?.status?.name) {
    const annotationPassed = isPassedStatusName(
      latestPartAnnotation.status.name
    );

    return {
      passed: getEffectiveTestResultStatus(test) === 'Pass',
      label: getTestResultLabel(test),
      count: `${passedMetrics}/${totalMetrics}`,
      isOverruled: true,
      hasConflict: false,
      automatedStatus,
      hasExecutionError: false,
      annotationData: {
        annotator: latestPartAnnotation.user?.name || 'Unknown',
        comments: latestPartAnnotation.comments ?? '',
        updated_at: latestPartAnnotation.updated_at,
        newStatus: annotationPassed ? 'passed' : 'failed',
      },
    };
  }

  return {
    passed: getEffectiveTestResultStatus(test) === 'Pass',
    label: getTestResultLabel(test),
    count: `${passedMetrics}/${totalMetrics}`,
    isOverruled: false,
    hasConflict: false,
    automatedStatus,
    hasExecutionError: false,
  };
}

export function getExecutionErrorTooltip(
  test: TestResultDetail,
  status: TestResultDisplayStatus,
  requirements?: Array<{ id: string; metrics: Array<unknown> }>
): string {
  if (!status.hasExecutionError) return '';

  // Was a local reimplementation that only matched failures carrying an HTTP status and
  // only read the flat shape, so SDK/connector errors and every multi-turn failure fell
  // through to the generic message.
  const failure = getEndpointFailure(test.test_output);
  if (failure) return failure.summary;

  const requirement = test.test?.requirement;
  if (requirement && requirements) {
    const reqData = requirements.find(r => r.id === requirement.id);
    if (reqData && reqData.metrics.length === 0) {
      return `No metrics to evaluate because the requirement "${requirement.name}" has no metrics configured`;
    }
  }

  return status.errorReason || '';
}

export { truncateText };
