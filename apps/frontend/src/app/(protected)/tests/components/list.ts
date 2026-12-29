import {
  insightsTestsQuery,
  type InsightsFailedTestsFilter,
} from '@/app/(protected)/insights/utils/insights-failed-tests';
import type { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';
import { Capability } from '@/constants/capabilities';
import { defineList } from '@/utils/list';
import { PAGE_HEADERS } from '@/constants/page-headers';

/** `value` is a `PresenceFilterValue` ('all'/'with'/'without') at every call site. */
function presenceClause(
  relationship: string,
  value: string
): string | undefined {
  if (value === 'with') return `${relationship}/any()`;
  if (value === 'without') return `not ${relationship}/any()`;
  return undefined;
}

/** Shared with the embedded test-set tests grid, which filters the same entity. */
export const TESTS_FILTERS = {
  search: {
    kind: 'search',
    columns: [
      'prompt/content',
      'requirement/name',
      'topic/name',
      'category/name',
    ],
    navs: [{ nav: '_tags_relationship', columns: ['tag/name'] }],
  },
  testType: { kind: 'enum', column: 'test_type/type_value' },
  requirement: { kind: 'enum', column: 'requirement/name' },
  category: { kind: 'enum', column: 'category/name' },
  topic: { kind: 'enum', column: 'topic/name' },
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
} as const;

/**
 * SSR-prefetched, except when the page is opened from Insights: that shows
 * `testsListFromInsights`, so `tests/page.tsx` skips the prefetch.
 */
export const testsList = defineList<TestDetail, typeof TESTS_FILTERS>({
  title: PAGE_HEADERS.tests.title,
  description: PAGE_HEADERS.tests.description,
  resource: 'tests',
  capability: Capability.Test.READ,
  defaultPageSize: 25,
  filters: TESTS_FILTERS,
  list: (factory: ApiClientFactory, params) => {
    const { $filter, ...rest } = params;
    return factory.getTestsClient().getTests({ ...rest, filter: $filter });
  },
  delete: {
    bulk: (factory: ApiClientFactory, ids: string[]) =>
      factory.getTestsClient().bulkDeleteTests(ids),
    capability: Capability.Test.DELETE,
    capabilityMode: 'row',
    // Selected tests can also be assigned to a test set.
    selectAnyRow: true,
    labelSingular: 'test',
    labelPlural: 'tests',
    confirmMessage: count =>
      count === 1
        ? 'Are you sure you want to delete this test? Related data will not be deleted.'
        : `Are you sure you want to delete ${count} tests? Don't worry, related data will not be deleted, only these records.`,
  },
});

/** The same list, of only the tests behind an Insights number. */
export function testsListFromInsights(
  filter: InsightsFailedTestsFilter
): typeof testsList {
  return {
    ...testsList,
    list: (factory, { $filter, ...rest }) =>
      factory.getTestsClient().getTests({
        ...rest,
        filter: $filter,
        insights: insightsTestsQuery(filter),
      }),
  };
}
