import type { GridFilterModel } from '@mui/x-data-grid';
import type { TestFilters } from './TestFilterDrawer';
import {
  appendPresenceFilterItems,
  stripPresenceFilterItems,
} from '@/components/common/presence-filter';

export const TEST_DRAWER_FILTER_FIELDS = [
  'test_type.type_value',
  'requirement.name',
  'category.name',
  'topic.name',
] as const;

export function applyQuickFilterToModel(
  prev: GridFilterModel,
  searchQuery: string
): GridFilterModel {
  const otherItems = prev.items.filter(item => item.field !== 'quickFilter');
  const items = searchQuery
    ? [
        ...otherItems,
        {
          id: 'quickFilter',
          field: 'quickFilter',
          operator: 'contains',
          value: searchQuery,
        },
      ]
    : otherItems;
  return { ...prev, items };
}

export function applyTestTypeFilterToModel(
  prev: GridFilterModel,
  typeFilter: string
): GridFilterModel {
  const otherItems = prev.items.filter(
    item => item.field !== 'test_type.type_value'
  );
  const items =
    typeFilter && typeFilter !== 'all'
      ? [
          ...otherItems,
          {
            id: 'test_type.type_value',
            field: 'test_type.type_value',
            operator: 'equals',
            value: typeFilter,
          },
        ]
      : otherItems;
  return { ...prev, items };
}

export function applyTestDrawerFiltersToModel(
  prev: GridFilterModel,
  drawerFilters: TestFilters
): GridFilterModel {
  const otherItems = stripPresenceFilterItems(
    prev.items.filter(
      item =>
        !TEST_DRAWER_FILTER_FIELDS.includes(
          item.field as (typeof TEST_DRAWER_FILTER_FIELDS)[number]
        )
    )
  );
  const drawerItems: GridFilterModel['items'] = [];

  if (drawerFilters.testType) {
    drawerItems.push({
      id: 'test_type.type_value',
      field: 'test_type.type_value',
      operator: 'equals',
      value: drawerFilters.testType,
    });
  }
  if (drawerFilters.requirement) {
    drawerItems.push({
      id: 'requirement.name',
      field: 'requirement.name',
      operator: 'equals',
      value: drawerFilters.requirement,
    });
  }
  if (drawerFilters.category) {
    drawerItems.push({
      id: 'category.name',
      field: 'category.name',
      operator: 'equals',
      value: drawerFilters.category,
    });
  }
  if (drawerFilters.topic) {
    drawerItems.push({
      id: 'topic.name',
      field: 'topic.name',
      operator: 'equals',
      value: drawerFilters.topic,
    });
  }

  return {
    ...prev,
    items: appendPresenceFilterItems([...otherItems, ...drawerItems], {
      tags: drawerFilters.tags,
      comments: drawerFilters.comments,
      tasks: drawerFilters.tasks,
    }),
  };
}
