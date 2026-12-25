import type { TraceRescoreRequest } from '@/utils/api-client/interfaces/trace-rescore';
import type { TraceDrawerFilters } from './trace-filter-params';

/** The re-score button's label and the dialog's title. */
export const RESCORE_TRACES_LABEL = 'Re-score traces';

/** The switch that reveals the grid's checkbox column, as every other grid labels it. */
export const SELECT_TRACES_LABEL = 'Select traces';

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

/**
 * What a re-score covers.
 *
 * `filters` is what the page lists, `selected` the rows ticked in it, and `everything`
 * the whole project with no filter at all. A page filtered by a test run re-scores that run.
 */
export type RescoreScopeKind = 'filters' | 'selected' | 'everything';

export interface RescoreScope {
  request: TraceRescoreRequest;
  /** Which filters the re-score uses, and which of the active ones it doesn't. */
  note: string;
}

/**
 * What the re-score covers: the test run when the page is filtered by one, else the
 * project's production traces `kind` picks. `time` holds the resolved bounds.
 */
export function rescoreScope(
  projectId: string,
  filters: TraceDrawerFilters,
  time: { start_time_after?: string; start_time_before?: string },
  search: string,
  kind: RescoreScopeKind = 'filters',
  selectedTraceIds: string[] = []
): RescoreScope {
  if (filters.testRunId) {
    return {
      request: { project_id: projectId, test_run_id: filters.testRunId },
      note: 'Re-scores the test run: a new run judges its results again.',
    };
  }
  if (kind === 'selected') {
    return {
      request: { project_id: projectId, trace_ids: selectedTraceIds },
      note: 'Only the production traces ticked in the list. Clearing the selection falls back to the page\u2019s filters.',
    };
  }
  if (kind === 'everything') {
    return {
      request: { project_id: projectId },
      note: 'The production traces of this project, whatever the page is filtered to.',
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
