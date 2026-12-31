import type { ApiClientFactory } from '@/utils/api-client/client-factory';
import type {
  TestRunBulkDeleteResponse,
  TestRunDetail,
} from '@/utils/api-client/interfaces/test-run';
import { Capability } from '@/constants/capabilities';
import { defineList } from '@/utils/list';
import { escapeODataValue } from '@/utils/odata-filter';
import { PAGE_HEADERS } from '@/constants/page-headers';
import { DEVELOPMENT_SOURCE, RUN_ORIGIN } from '@/constants/run-origin';
import { SCHEDULE_TRIGGER } from '@/constants/test-run-schedules';

/** `value` is a `PresenceFilterValue` ('all'/'with'/'without') at every call site. */
function presenceClause(
  relationship: string,
  value: string
): string | undefined {
  if (value === 'with') return `${relationship}/any()`;
  if (value === 'without') return `not ${relationship}/any()`;
  return undefined;
}

function containsClause(column: string, value: string): string | undefined {
  return value.trim()
    ? `contains(tolower(${column}),tolower('${escapeODataValue(value.trim())}'))`
    : undefined;
}

/** What a Source filter value says about where a run was started. */
const SOURCE_FILTER: Record<string, string | undefined> = {
  [DEVELOPMENT_SOURCE]: `origin eq '${RUN_ORIGIN.LOCAL}'`,
  [SCHEDULE_TRIGGER.MANUAL]: `origin ne '${RUN_ORIGIN.LOCAL}'`,
};

const TEST_RUNS_FILTERS = {
  search: {
    kind: 'search',
    columns: [
      'name',
      'test_configuration/test_set/name',
      'test_configuration/endpoint/name',
      'user/name',
      'status/name',
      // A batch is found by its name or set tag, which every run of it carries.
      'batch_name',
      'batch_set_tag',
    ],
    navs: [{ nav: '_tags_relationship', columns: ['tag/name'] }],
  },
  status: { kind: 'enum', column: 'status/name' },
  testSet: {
    kind: 'raw',
    toOData: (value: string) =>
      containsClause('test_configuration/test_set/name', value),
  },
  endpoint: {
    kind: 'raw',
    toOData: (value: string) =>
      containsClause('test_configuration/endpoint/name', value),
  },
  executor: {
    kind: 'raw',
    toOData: (value: string) => containsClause('user/name', value),
  },
  tag: {
    kind: 'raw',
    toOData: (value: string) =>
      value.trim()
        ? `_tags_relationship/any(x: contains(tolower(x/tag/name),tolower('${escapeODataValue(value.trim())}')))`
        : undefined,
  },
  tagsPresence: {
    kind: 'raw',
    toOData: (value: string) => presenceClause('_tags_relationship', value),
  },
  commentsPresence: {
    kind: 'raw',
    toOData: (value: string) => presenceClause('comments', value),
  },
  tasksPresence: {
    kind: 'raw',
    toOData: (value: string) => presenceClause('tasks', value),
  },
  // Not OData -- surfaced as `has_experiment`/`in_batch`/`has_annotations` top-level params via `extraParams`.
  runKind: { kind: 'raw', toOData: () => undefined },
  annotations: { kind: 'raw', toOData: () => undefined },
  // What started the run. 'manual' and 'schedule' also set the `trigger` param below.
  source: {
    kind: 'raw',
    toOData: (value: string) => SOURCE_FILTER[value],
  },
} as const;

export const testRunsList = defineList<TestRunDetail, typeof TEST_RUNS_FILTERS>(
  {
    title: PAGE_HEADERS.testRuns.title,
    description: PAGE_HEADERS.testRuns.description,
    resource: 'test runs',
    capability: Capability.TestRun.READ,
    defaultPageSize: 50,
    filters: TEST_RUNS_FILTERS,
    extraParams: filters => ({
      // A batch is one row, found by any of its runs; it opens on the batch page.
      group_batches: true,
      ...(filters.runKind === 'tests' ? { has_experiment: false } : {}),
      ...(filters.runKind === 'experiments' ? { has_experiment: true } : {}),
      ...(filters.runKind === 'batches' ? { in_batch: true } : {}),
      ...(filters.annotations === 'with' ? { has_annotations: true } : {}),
      ...(filters.annotations === 'without' ? { has_annotations: false } : {}),
      ...(filters.source === 'manual' || filters.source === 'schedule'
        ? { trigger: filters.source }
        : {}),
    }),
    list: (factory: ApiClientFactory, params) => {
      const { $filter, ...rest } = params;
      return factory
        .getTestRunsClient()
        .getTestRuns({ ...rest, filter: $filter });
    },
    delete: {
      bulk: (factory: ApiClientFactory, ids: string[]) =>
        factory.getTestRunsClient().bulkDeleteTestRuns(ids),
      capability: Capability.TestRun.DELETE,
      capabilityMode: 'row',
      labelSingular: 'test run',
      labelPlural: 'test runs',
      getSkippedCount: (response: TestRunBulkDeleteResponse) =>
        response.forbidden_ids.length,
      skippedReason: 'not yours to delete',
      // A batch row offers no delete: it would only remove the batch's first run.
      notSelectableReason:
        "Can't be deleted here: only its owner can, and never a whole batch",
      confirmMessage: count =>
        count === 1
          ? 'Are you sure you want to delete this test run? Related data will not be deleted.'
          : `Are you sure you want to delete ${count} test runs? Related data will not be deleted.`,
    },
  }
);
