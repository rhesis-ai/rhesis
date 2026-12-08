import type { TraceRescoreRequest } from '@/utils/api-client/interfaces/trace-rescore';
import type { TraceDrawerFilters } from './trace-filter-params';

/** The re-score button's label and the dialog's title. */
export const RESCORE_TRACES_LABEL = 'Re-score traces';

/** The page's filters a re-score can't take, by the name the note gives them. */
const NOT_APPLIED: [string, (f: TraceDrawerFilters) => unknown][] = [
  ['endpoint', f => f.endpointId],
  ['evaluation status', f => f.traceMetricsStatus],
  ['providers', f => f.providers?.length],
  ['agents', f => f.agents?.length],
  ['trace type', f => f.traceType],
  ['trace source', f => f.traceSource],
  ['test result', f => f.testResultId],
  ['test', f => f.testId],
];

export interface RescoreScope {
  request: TraceRescoreRequest;
  /** Which filters the re-score uses, and which of the active ones it doesn't. */
  note: string;
}

/**
 * The re-score of what the traces page lists: the test run when it is filtered by one,
 * else the project's production traces in the environment and time range. `time` holds
 * the resolved bounds.
 */
export function rescoreScope(
  projectId: string,
  filters: TraceDrawerFilters,
  time: { start_time_after?: string; start_time_before?: string },
  search: string
): RescoreScope {
  if (filters.testRunId) {
    return {
      request: { project_id: projectId, test_run_id: filters.testRunId },
      note: 'Re-scores the test run: a new run judges its results again.',
    };
  }
  const request: TraceRescoreRequest = {
    project_id: projectId,
    ...(filters.environment ? { environment: filters.environment } : {}),
    ...(time.start_time_after ? { since: time.start_time_after } : {}),
    ...(time.start_time_before ? { until: time.start_time_before } : {}),
  };
  const used = [
    'this project',
    filters.environment && `environment ${filters.environment}`,
    (time.start_time_after || time.start_time_before) && 'the time range',
  ].filter(Boolean);
  const skipped = [
    ...(search.trim() ? ['search'] : []),
    ...NOT_APPLIED.filter(([, active]) => active(filters)).map(
      ([name]) => name
    ),
  ];
  const note =
    `Takes the newest production traces matching ${joined(used as string[])}.` +
    (skipped.length
      ? ` It doesn't apply the ${joined(skipped)} ${skipped.length > 1 ? 'filters' : 'filter'}.`
      : '');
  return { request, note };
}

/** "a", "a and b", "a, b and c". */
function joined(parts: string[]): string {
  return parts.length < 2
    ? parts.join('')
    : `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`;
}
