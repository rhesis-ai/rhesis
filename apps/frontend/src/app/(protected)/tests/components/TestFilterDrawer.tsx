'use client';

import * as React from 'react';
import { Autocomplete, Box, TextField } from '@mui/material';
import {
  FilterDrawerShell,
  FilterSection,
  filterChipSx,
  filterDrawerTextFieldSx,
} from '@/components/common/FilterDrawer';
import { FACET_OPTIONS } from '@/constants/test-facets';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';
import { useTestFacets } from '@/hooks/useLookups';
import ActivityPresenceFiltersSection from '@/components/common/ActivityPresenceFilters';
import {
  EMPTY_ACTIVITY_PRESENCE_FILTERS,
  countActivePresenceFilters,
  hasActivePresenceFilters,
  type ActivityPresenceFilters,
} from '@/components/common/presence-filter';

export interface TestFilters {
  /** Scripted or simulated; '' for both. */
  facet: string;
  /** requirement/name equals */
  requirement: string;
  /** topic/name equals */
  topic: string;
  tags: ActivityPresenceFilters['tags'];
  comments: ActivityPresenceFilters['comments'];
  tasks: ActivityPresenceFilters['tasks'];
}

export const EMPTY_TEST_FILTERS: TestFilters = {
  facet: '',
  requirement: '',
  topic: '',
  ...EMPTY_ACTIVITY_PRESENCE_FILTERS,
};

export function hasActiveTestFilters(f: TestFilters): boolean {
  return (
    f.facet !== '' ||
    f.requirement !== '' ||
    f.topic !== '' ||
    hasActivePresenceFilters(f)
  );
}

export function countActiveTestFilters(f: TestFilters): number {
  return (
    (f.facet !== '' ? 1 : 0) +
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
      <FilterSection title={SPEC_COPY.RUNS_AS}>
        <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
          {FACET_OPTIONS.map(opt => (
            <Box
              key={opt.value}
              component="button"
              type="button"
              aria-pressed={draft.facet === opt.value}
              onClick={() =>
                setDraft(prev => ({
                  ...prev,
                  facet: prev.facet === opt.value ? '' : opt.value,
                }))
              }
              sx={filterChipSx(draft.facet === opt.value)}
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
