import { PAGE_HEADERS } from '@/constants/page-headers';
import type { ApiClientFactory } from '@/utils/api-client/client-factory';
import { Capability } from '@/constants/capabilities';
import { escapeODataValue } from '@/utils/odata-filter';
import { defineList, type FiltersOf, type ListSort } from '@/utils/list';

/** Tag applied to OWASP metrics by the tag_owasp_metrics_and_behaviors migration. */
export const OWASP_METRIC_TAG_NAME = 'OWASP';
/**
 * Pseudo-backend pill value for the OWASP tag -- no metric actually has this
 * as its `backend_type`, so it's mapped to a tag-based OData clause instead
 * of the usual `backend_type/type_value eq ...` comparison.
 */
export const OWASP_METRIC_FILTER_VALUE = 'owasp';

/** Backends whose names are acronyms rather than words. */
const BACKEND_LABELS: Record<string, string> = { sdk: 'SDK' };

/** Quick-filter backends shown first, in this order; the rest follow alphabetically. */
const LEADING_BACKENDS = ['custom', 'sdk'];

/** Display name of a metric backend: "SDK" for sdk, otherwise the word capitalized. */
export function backendLabel(backend: string): string {
  const key = backend.toLowerCase();
  return BACKEND_LABELS[key] ?? key.charAt(0).toUpperCase() + key.slice(1);
}

/** Backend values ordered for the quick filter: custom and sdk first. */
export function orderBackends(backends: string[]): string[] {
  const rank = (b: string) => {
    const i = LEADING_BACKENDS.indexOf(b.toLowerCase());
    return i === -1 ? LEADING_BACKENDS.length : i;
  };
  return [...backends].sort((a, b) => rank(a) - rank(b) || a.localeCompare(b));
}

/**
 * OData $select expression for the metrics list -- trims the
 * response to only the fields the grid/filters render. Shared between the
 * server component (initial page fetch) and the client component
 * (subsequent pagination/filter fetches) so both request the same shape.
 */
export const METRICS_SELECT =
  'name,description,score_type,config,target_summary,target_summary_short,saved_target,metric_type,backend_type,requirements,tags,tuning_cases_count,permitted_actions';

const METRICS_FILTERS = {
  search: { kind: 'search', columns: ['name', 'description'] },
  // `tolower` only on the left -- kept asymmetric to match the backend
  // column's actual casing instead of the usual case-insensitive compare.
  backend: {
    kind: 'raw',
    multi: true,
    toOData: (value: string[]) => {
      const values = value.filter(Boolean);
      if (values.length === 0) return undefined;
      const clauses = values.map(b =>
        b === OWASP_METRIC_FILTER_VALUE
          ? `_tags_relationship/any(x: tolower(x/tag/name) eq tolower('${escapeODataValue(OWASP_METRIC_TAG_NAME)}'))`
          : `tolower(backend_type/type_value) eq '${escapeODataValue(b)}'`
      );
      return clauses.length === 1 ? clauses[0] : `(${clauses.join(' or ')})`;
    },
  },
  type: { kind: 'multiEnum', column: 'metric_type/type_value' },
  scoreType: { kind: 'multiEnum', column: 'score_type' },
  requirement: { kind: 'navAny', nav: 'requirements', column: 'x/name' },
  // Not an OData clause: the backend filters `config.target.on` through a
  // dedicated query param, see `extraParams` below.
  target: { kind: 'raw', multi: true },
  // Metrics that follow one of these saved targets.
  savedTarget: {
    kind: 'raw',
    multi: true,
    toOData: (value: string[]) => {
      const clauses = value
        .filter(Boolean)
        .map(id => `saved_target_id eq '${escapeODataValue(id)}'`);
      if (clauses.length === 0) return undefined;
      return clauses.length === 1 ? clauses[0] : `(${clauses.join(' or ')})`;
    },
  },
} as const;

/** What the cards can be sorted by, under the name the URL keeps. */
export const METRIC_SORTS = {
  name: { label: 'Name (A–Z)', by: 'name', order: 'asc' },
  name_desc: { label: 'Name (Z–A)', by: 'name', order: 'desc' },
  newest: { label: 'Newest first', by: 'created_at', order: 'desc' },
  updated: { label: 'Recently updated', by: 'updated_at', order: 'desc' },
} as const satisfies Record<string, ListSort & { label: string }>;

export type MetricSort = keyof typeof METRIC_SORTS;

export const DEFAULT_METRIC_SORT: MetricSort = 'name';

export const METRIC_SORT_OPTIONS = (
  Object.keys(METRIC_SORTS) as MetricSort[]
).map(value => ({ value, label: METRIC_SORTS[value].label }));

export const metricsList = defineList({
  title: PAGE_HEADERS.metrics.title,
  description: PAGE_HEADERS.metrics.description,
  resource: 'metrics',
  capability: Capability.Metric.READ,
  defaultPageSize: 25,
  defaultSort: METRIC_SORTS[DEFAULT_METRIC_SORT],
  filters: METRICS_FILTERS,
  list: (factory: ApiClientFactory, params) =>
    factory.getMetricsClient().getMetrics(params),
  extraParams: (filters: FiltersOf<typeof METRICS_FILTERS>) => ({
    $select: METRICS_SELECT,
    ...(filters.target.length > 0 ? { target: filters.target.join(',') } : {}),
  }),
});
