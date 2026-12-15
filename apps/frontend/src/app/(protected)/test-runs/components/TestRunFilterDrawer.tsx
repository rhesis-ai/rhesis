'use client';

import * as React from 'react';
import { EntityType } from '@/types/entity-type';
import {
  SCHEDULE_TRIGGER,
  type ScheduleTrigger,
} from '@/constants/test-run-schedules';
import { Autocomplete, Box, TextField } from '@mui/material';
import {
  FilterDrawerShell,
  FilterSection,
  filterChipSx,
  filterDrawerTextFieldSx,
} from '@/components/common/FilterDrawer';
import {
  useEndpoints,
  useRunTestSets,
  useTags,
  useUsers,
} from '@/hooks/useLookups';
import ActivityPresenceFiltersSection from '@/components/common/ActivityPresenceFilters';
import {
  countActivePresenceFilters,
  hasActivePresenceFilters,
  type ActivityPresenceFilters,
} from '@/components/common/presence-filter';

export type RunKindFilter = 'all' | 'tests' | 'experiments';
/** Runs started as part of a batch, or on their own. */
export type GroupingFilter = 'all' | 'single' | 'batch';
export type SourceFilter = 'all' | ScheduleTrigger;

export interface TestRunFilters {
  /** test_configuration/test_set/name contains */
  testSet: string;
  /** test_configuration/endpoint/name contains */
  endpoint: string;
  /** user/name contains (executor) */
  executor: string;
  /** tags contains */
  tag: string;
  /** surfaced as `has_experiment` via `extraParams`, see list.ts */
  runKind: RunKindFilter;
  /** surfaced as `in_batch` via `extraParams`, see list.ts */
  grouping: GroupingFilter;
  /** surfaced as `trigger` via `extraParams`, see list.ts */
  source: SourceFilter;
  tags: ActivityPresenceFilters['tags'];
  annotations: ActivityPresenceFilters['annotations'];
  comments: ActivityPresenceFilters['comments'];
  tasks: ActivityPresenceFilters['tasks'];
}

export const EMPTY_TEST_RUN_FILTERS: TestRunFilters = {
  testSet: '',
  endpoint: '',
  executor: '',
  tag: '',
  runKind: 'all',
  grouping: 'all',
  source: 'all',
  tags: 'all',
  annotations: 'all',
  comments: 'all',
  tasks: 'all',
};

export function hasActiveTestRunFilters(f: TestRunFilters): boolean {
  return (
    f.testSet !== '' ||
    f.endpoint !== '' ||
    f.executor !== '' ||
    f.tag !== '' ||
    f.runKind !== 'all' ||
    f.grouping !== 'all' ||
    f.source !== 'all' ||
    hasActivePresenceFilters(f)
  );
}

export function countActiveTestRunFilters(f: TestRunFilters): number {
  return (
    (f.testSet !== '' ? 1 : 0) +
    (f.endpoint !== '' ? 1 : 0) +
    (f.executor !== '' ? 1 : 0) +
    (f.tag !== '' ? 1 : 0) +
    (f.runKind !== 'all' ? 1 : 0) +
    (f.grouping !== 'all' ? 1 : 0) +
    (f.source !== 'all' ? 1 : 0) +
    countActivePresenceFilters(f)
  );
}

const RUN_KIND_OPTIONS: { label: string; value: RunKindFilter }[] = [
  { label: 'Tests', value: 'tests' },
  { label: 'Experiments', value: 'experiments' },
];

const GROUPING_OPTIONS: { label: string; value: GroupingFilter }[] = [
  { label: 'Single runs', value: 'single' },
  { label: 'Batches', value: 'batch' },
];

const SOURCE_OPTIONS: { label: string; value: ScheduleTrigger }[] = [
  { label: 'Manual', value: SCHEDULE_TRIGGER.MANUAL },
  { label: 'Schedule', value: SCHEDULE_TRIGGER.SCHEDULE },
];

const textFieldSx = filterDrawerTextFieldSx;

interface TestRunFilterDrawerProps {
  open: boolean;
  onClose: () => void;
  filters: TestRunFilters;
  onApply: (filters: TestRunFilters) => void;
}

export default function TestRunFilterDrawer({
  open,
  onClose,
  filters,
  onApply,
}: TestRunFilterDrawerProps) {
  const [draft, setDraft] = React.useState<TestRunFilters>(filters);

  // Suggestions, fetched only while the drawer is open. Typing still works
  // for values that aren't listed (freeSolo).
  const { data: rawTestSets, isLoading: loadingTestSets } =
    useRunTestSets(open);
  const { data: rawEndpoints, isLoading: loadingEndpoints } =
    useEndpoints(open);
  const { data: rawUsers, isLoading: loadingUsers } = useUsers(open);
  const { data: rawTags, isLoading: loadingTags } = useTags(
    open,
    EntityType.TEST_RUN
  );
  const loadingOptions =
    loadingTestSets || loadingEndpoints || loadingUsers || loadingTags;

  const testSetOptions = React.useMemo(
    () => (rawTestSets ?? []).map(ts => ts.name).filter(Boolean),
    [rawTestSets]
  );
  const endpointOptions = React.useMemo(
    () => (rawEndpoints ?? []).map(ep => ep.name).filter(Boolean),
    [rawEndpoints]
  );
  const executorOptions = React.useMemo(
    () =>
      (rawUsers ?? [])
        .map(
          user =>
            user.name ||
            `${user.given_name || ''} ${user.family_name || ''}`.trim() ||
            user.email
        )
        .filter(Boolean),
    [rawUsers]
  );
  const tagOptions = React.useMemo(
    () => (rawTags ?? []).map(tag => tag.name).filter(Boolean),
    [rawTags]
  );

  React.useEffect(() => {
    if (open) setDraft(filters);
  }, [open, filters]);

  const renderAutocomplete = (
    title: string,
    field: keyof Pick<
      TestRunFilters,
      'testSet' | 'endpoint' | 'executor' | 'tag'
    >,
    options: string[],
    placeholder: string
  ) => (
    <FilterSection title={title}>
      <Autocomplete
        freeSolo
        options={options}
        // Bind only the text: binding `value` too stops MUI filtering as you type.
        inputValue={draft[field]}
        loading={loadingOptions}
        onInputChange={(_, value) =>
          setDraft(prev => ({ ...prev, [field]: value }))
        }
        renderInput={params => (
          <TextField {...params} placeholder={placeholder} sx={textFieldSx} />
        )}
      />
    </FilterSection>
  );

  const handleReset = () => setDraft(EMPTY_TEST_RUN_FILTERS);

  const handleApply = () => {
    onApply(draft);
    onClose();
  };

  return (
    <FilterDrawerShell
      open={open}
      onClose={onClose}
      onReset={handleReset}
      onApply={handleApply}
    >
      <FilterSection title="Run Type">
        <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
          {RUN_KIND_OPTIONS.map(opt => (
            <Box
              key={opt.value}
              component="button"
              type="button"
              onClick={() =>
                setDraft(prev => ({
                  ...prev,
                  runKind: prev.runKind === opt.value ? 'all' : opt.value,
                }))
              }
              sx={filterChipSx(draft.runKind === opt.value)}
            >
              {opt.label}
            </Box>
          ))}
        </Box>
      </FilterSection>

      <FilterSection title="Batches">
        <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
          {GROUPING_OPTIONS.map(opt => (
            <Box
              key={opt.value}
              component="button"
              type="button"
              onClick={() =>
                setDraft(prev => ({
                  ...prev,
                  grouping: prev.grouping === opt.value ? 'all' : opt.value,
                }))
              }
              sx={filterChipSx(draft.grouping === opt.value)}
            >
              {opt.label}
            </Box>
          ))}
        </Box>
      </FilterSection>

      <FilterSection title="Source">
        <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
          {SOURCE_OPTIONS.map(opt => (
            <Box
              key={opt.value}
              component="button"
              type="button"
              onClick={() =>
                setDraft(prev => ({
                  ...prev,
                  source: prev.source === opt.value ? 'all' : opt.value,
                }))
              }
              sx={filterChipSx(draft.source === opt.value)}
            >
              {opt.label}
            </Box>
          ))}
        </Box>
      </FilterSection>

      {renderAutocomplete(
        'Test Set',
        'testSet',
        testSetOptions,
        'Select test set…'
      )}
      {renderAutocomplete(
        'Endpoint',
        'endpoint',
        endpointOptions,
        'Select endpoint…'
      )}
      {renderAutocomplete(
        'Executor',
        'executor',
        executorOptions,
        'Select executor…'
      )}
      {renderAutocomplete('Tags', 'tag', tagOptions, 'Select tag…')}

      <ActivityPresenceFiltersSection
        showAnnotations
        values={{
          tags: draft.tags,
          annotations: draft.annotations,
          comments: draft.comments,
          tasks: draft.tasks,
        }}
        onChange={next =>
          setDraft(prev => ({
            ...prev,
            tags: next.tags,
            annotations: next.annotations ?? 'all',
            comments: next.comments,
            tasks: next.tasks,
          }))
        }
      />
    </FilterDrawerShell>
  );
}
