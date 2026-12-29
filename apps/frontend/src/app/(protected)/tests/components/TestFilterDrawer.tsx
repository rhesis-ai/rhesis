'use client';

import * as React from 'react';
import { Autocomplete, Box, TextField } from '@mui/material';
import {
  FilterDrawerShell,
  FilterSection,
  filterChipSx,
  filterDrawerTextFieldSx,
} from '@/components/common/FilterDrawer';
import {
  SIMULATION_FILTER_OPTIONS,
  SIMULATION_FILTER_TITLE,
} from '@/constants/test-facets';
import { useTestFacets } from '@/hooks/useLookups';
import ActivityPresenceFiltersSection from '@/components/common/ActivityPresenceFilters';
import {
  EMPTY_ACTIVITY_PRESENCE_FILTERS,
  countActivePresenceFilters,
  hasActivePresenceFilters,
  type ActivityPresenceFilters,
} from '@/components/common/presence-filter';

export interface TestFilters {
  /** Has a simulation or not; '' for either. */
  simulation: string;
  /** requirement/name equals */
  requirement: string;
  /** topic/name equals */
  topic: string;
  tags: ActivityPresenceFilters['tags'];
  comments: ActivityPresenceFilters['comments'];
  tasks: ActivityPresenceFilters['tasks'];
}

export const EMPTY_TEST_FILTERS: TestFilters = {
  simulation: '',
  requirement: '',
  topic: '',
  ...EMPTY_ACTIVITY_PRESENCE_FILTERS,
};

export function hasActiveTestFilters(f: TestFilters): boolean {
  return (
    f.simulation !== '' ||
    f.requirement !== '' ||
    f.topic !== '' ||
    hasActivePresenceFilters(f)
  );
}

export function countActiveTestFilters(f: TestFilters): number {
  return (
    (f.simulation !== '' ? 1 : 0) +
    (f.requirement !== '' ? 1 : 0) +
    (f.topic !== '' ? 1 : 0) +
    countActivePresenceFilters(f)
  );
}

const textFieldSx = filterDrawerTextFieldSx;

interface TestFilterDrawerProps {
  open: boolean;
  onClose: () => void;
  filters: TestFilters;
  onApply: (filters: TestFilters) => void;
  /** Scope filter options to a test set. Omit for the global tests list. */
  testSetId?: string;
}

export default function TestFilterDrawer({
  open,
  onClose,
  filters,
  onApply,
  testSetId,
}: TestFilterDrawerProps) {
  const [draft, setDraft] = React.useState<TestFilters>(filters);

  const { data: facets, isLoading: loadingOptions } = useTestFacets(
    testSetId,
    open
  );

  const requirementOptions = facets?.requirements ?? [];
  const topicOptions = facets?.topics ?? [];

  React.useEffect(() => {
    if (open) setDraft(filters);
  }, [open, filters]);

  const handleReset = () => setDraft(EMPTY_TEST_FILTERS);

  const handleApply = () => {
    onApply(draft);
    onClose();
  };

  const renderAutocomplete = (
    title: string,
    field: keyof Pick<TestFilters, 'requirement' | 'topic'>,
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

  return (
    <FilterDrawerShell
      open={open}
      onClose={onClose}
      onReset={handleReset}
      onApply={handleApply}
    >
      <FilterSection title={SIMULATION_FILTER_TITLE}>
        <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
          {SIMULATION_FILTER_OPTIONS.map(opt => (
            <Box
              key={opt.value}
              component="button"
              type="button"
              aria-pressed={draft.simulation === opt.value}
              onClick={() =>
                setDraft(prev => ({
                  ...prev,
                  simulation: prev.simulation === opt.value ? '' : opt.value,
                }))
              }
              sx={filterChipSx(draft.simulation === opt.value)}
            >
              {opt.label}
            </Box>
          ))}
        </Box>
      </FilterSection>

      {renderAutocomplete(
        'Requirement',
        'requirement',
        requirementOptions,
        'Select requirement…'
      )}
      {renderAutocomplete('Topic', 'topic', topicOptions, 'Select topic…')}

      <ActivityPresenceFiltersSection
        values={{
          tags: draft.tags,
          comments: draft.comments,
          tasks: draft.tasks,
        }}
        onChange={next =>
          setDraft(prev => ({
            ...prev,
            tags: next.tags,
            comments: next.comments,
            tasks: next.tasks,
          }))
        }
      />
    </FilterDrawerShell>
  );
}
