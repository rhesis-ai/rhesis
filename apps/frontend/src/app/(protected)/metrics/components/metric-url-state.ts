import { isTargetOnValue } from '@/utils/metric-targets';
import { DEFAULT_METRIC_SORT, METRIC_SORTS, type MetricSort } from './list';
import type { FilterState } from './MetricsDirectoryTab';

const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function isUuid(value: string): boolean {
  return UUID_PATTERN.test(value);
}

/**
 * The metrics page keeps its sort and its quick and drawer filters in the URL, so going back
 * from a metric, a reload, or a shared link shows the same list. Search text
 * stays out: rewriting the URL on every keystroke would flood the history.
 */

const LIST_KEYS = {
  backend: 'backend',
  type: 'type',
  scoreType: 'score_type',
  target: 'target',
  savedTarget: 'saved_target',
} as const satisfies Partial<Record<keyof FilterState, string>>;

const REQUIREMENT_PARAM = 'requirement';
const SORT_PARAM = 'sort';

const SCORE_TYPES = ['numeric', 'categorical'];

const NEWEST: MetricSort = 'newest';

/** The metrics page with the newest first, so one just created is at the top. */
export const NEWEST_METRICS_HREF = `/metrics?${SORT_PARAM}=${NEWEST}`;

/** Every URL key this module owns, so writing filters clears stale ones first. */
const FILTER_PARAMS = [...Object.values(LIST_KEYS), REQUIREMENT_PARAM];

const EMPTY_METRIC_FILTERS: FilterState = {
  search: '',
  backend: [],
  type: [],
  scoreType: [],
  target: [],
  savedTarget: [],
  requirement: '',
};

/** Values that don't parse are dropped, so a hand-edited link can't break the page. */
export function filtersFromSearchParams(params: URLSearchParams): FilterState {
  const all = (key: string) => params.getAll(key).filter(Boolean);
  return {
    ...EMPTY_METRIC_FILTERS,
    backend: all(LIST_KEYS.backend),
    type: all(LIST_KEYS.type),
    scoreType: all(LIST_KEYS.scoreType).filter(v => SCORE_TYPES.includes(v)),
    target: all(LIST_KEYS.target).filter(isTargetOnValue),
    savedTarget: all(LIST_KEYS.savedTarget).filter(isUuid),
    requirement: params.get(REQUIREMENT_PARAM) ?? '',
  };
}

/** The sort the URL asks for; the default when missing or unknown. */
export function sortFromSearchParams(params: URLSearchParams): MetricSort {
  const sort = params.get(SORT_PARAM) ?? '';
  return Object.prototype.hasOwnProperty.call(METRIC_SORTS, sort)
    ? (sort as MetricSort)
    : DEFAULT_METRIC_SORT;
}

/** *current* with the filters and sort replaced. Other params (`assignMode`, ...) are kept. */
export function withMetricUrlState(
  current: URLSearchParams,
  filters: FilterState,
  sort: MetricSort = DEFAULT_METRIC_SORT
): URLSearchParams {
  const next = new URLSearchParams(current);
  FILTER_PARAMS.forEach(key => next.delete(key));

  for (const [field, key] of Object.entries(LIST_KEYS) as [
    keyof typeof LIST_KEYS,
    string,
  ][]) {
    filters[field].forEach(value => next.append(key, value));
  }
  if (filters.requirement.trim()) {
    next.set(REQUIREMENT_PARAM, filters.requirement);
  }
  if (sort === DEFAULT_METRIC_SORT) next.delete(SORT_PARAM);
  else next.set(SORT_PARAM, sort);
  return next;
}

/** True when the URL narrows or reorders the list, so the prefetched first page won't match. */
export function changesMetricList(params: URLSearchParams): boolean {
  // Parsed rather than key presence, so an empty or invalid value doesn't skip the prefetch.
  const filters = filtersFromSearchParams(params);
  return (
    (Object.keys(LIST_KEYS) as (keyof typeof LIST_KEYS)[]).some(
      field => filters[field].length > 0
    ) ||
    filters.requirement.trim() !== '' ||
    sortFromSearchParams(params) !== DEFAULT_METRIC_SORT
  );
}
