import type { ApiClientFactory } from '@/utils/api-client/client-factory';
import { Capability } from '@/constants/capabilities';
import { defineList } from '@/utils/list';
import { PAGE_HEADERS } from '@/constants/page-headers';

const TASKS_FILTERS = {
  search: { kind: 'search', columns: ['title', 'description'] },
  status: { kind: 'enum', column: 'status/name' },
  priority: { kind: 'enum', column: 'priority/type_value' },
  assignee: { kind: 'enum', column: 'assignee/name' },
} as const;

/**
 * Not SSR-prefetched, unlike most other directories: tasks must always
 * refetch on arrival (a task assigned to you while elsewhere must show up),
 * which server-rendered `initialData` would short-circuit on the client.
 */
export const tasksList = defineList({
  title: PAGE_HEADERS.tasks.title,
  description: PAGE_HEADERS.tasks.description,
  resource: 'tasks',
  capability: Capability.Task.READ,
  defaultPageSize: 25,
  filters: TASKS_FILTERS,
  list: (factory: ApiClientFactory, params) =>
    factory.getTasksClient().getTasks(params),
  delete: {
    bulk: (factory: ApiClientFactory, ids: string[]) =>
      factory.getTasksClient().bulkDeleteTasks(ids),
    capability: Capability.Task.DELETE,
    capabilityMode: 'row',
    labelSingular: 'task',
    labelPlural: 'tasks',
    getSkippedCount: response => response.forbidden_ids.length,
    skippedReason: 'not yours to delete',
  },
});
