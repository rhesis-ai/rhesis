import type { GridSortModel } from '@mui/x-data-grid';

const GRID_TO_API_SORT_FIELD: Record<string, string> = {
  'counts.comments': 'comments_count',
  'counts.tasks': 'tasks_count',
  'counts.annotated_tests': 'annotated_tests_count',
  tags: 'tags_count',
  // Usage totals, aggregated from the run's traces rather than stored on it. The API
  // name drops the `usage.` prefix the grid needs to read the nested value.
  'usage.total_tokens': 'total_tokens',
  'usage.total_input_tokens': 'total_input_tokens',
  'usage.total_output_tokens': 'total_output_tokens',
  'usage.total_cost_usd': 'total_cost_usd',
  'usage.total_input_cost_usd': 'total_input_cost_usd',
  'usage.total_output_cost_usd': 'total_output_cost_usd',
  'usage.models': 'model',
  // The traces grid carries the same list at the top level of its row.
  models: 'model',
  'test_configuration.endpoint.name': 'endpoint.name',
  'test_configuration.test_set.name': 'test_set.name',
  // The jobs grid shows the starter's display name, a property; sort by their name.
  user_display_name: 'user.name',
};

export function gridSortToApiParams(sortModel: GridSortModel): {
  sort_by: string;
  sort_order: 'asc' | 'desc';
} {
  const active = sortModel[0];
  if (!active?.field || !active.sort) {
    return { sort_by: 'created_at', sort_order: 'desc' };
  }

  return {
    sort_by: GRID_TO_API_SORT_FIELD[active.field] ?? active.field,
    sort_order: active.sort,
  };
}
