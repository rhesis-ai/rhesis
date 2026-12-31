'use client';

import * as React from 'react';
import { Autocomplete, TextField } from '@mui/material';
import { useQuery } from '@tanstack/react-query';
import {
  FilterSection,
  filterDrawerTextFieldSx,
} from '@/components/common/FilterDrawer';
import { insightsRunPickerKeys } from '@/constants/query-keys';
import { useDebouncedSearch } from '@/hooks/useDebouncedSearch';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import {
  fetchInsightsRunsByIds,
  searchInsightsRuns,
  type InsightsRunPickerScope,
} from '../utils/requirement-insights-utils';
import {
  formatInsightsTestRunLabel,
  InsightsTestRunOption,
} from '../utils/insights-filter-utils';

interface InsightsTestRunFilterSectionProps extends InsightsRunPickerScope {
  /** Whether the drawer is open; nothing loads before that. */
  open: boolean;
  /** The picked runs. Empty means every run. */
  selectedIds: string[];
  onSelectedIdsChange: (ids: string[]) => void;
}

/** Picks single test runs, searching on the server as you type. */
export default function InsightsTestRunFilterSection({
  open,
  selectedIds,
  onSelectedIdsChange,
  endpointId,
  timeRange,
  includeExperiments,
  includeDevRuns,
  runTags,
}: InsightsTestRunFilterSectionProps) {
  const enabled = useIsAuthenticated() && open && !!endpointId;
  const scope = {
    endpointId,
    timeRange,
    includeExperiments,
    includeDevRuns,
    runTags,
  };
  const [input, setInput] = React.useState('');
  const search = useDebouncedSearch(input);
  // Names for runs picked just now, until the lookup below includes them.
  const [justPicked, setJustPicked] = React.useState<InsightsTestRunOption[]>(
    []
  );

  const found = useQuery({
    queryKey: insightsRunPickerKeys.search(scope, search),
    queryFn: () => searchInsightsRuns(scope, search),
    enabled,
    // Runs finish all the time, so each opening of the drawer asks again.
    staleTime: 0,
  });
  const options = (found.data?.runs ?? []).map(run => ({
    id: run.id,
    label: formatInsightsTestRunLabel(run),
  }));

  // The filter stores ids only, so the names of picked runs are looked up.
  const picked = useQuery({
    queryKey: insightsRunPickerKeys.picked(scope, selectedIds),
    queryFn: () => fetchInsightsRunsByIds(scope, selectedIds),
    enabled: enabled && selectedIds.length > 0,
  });

  // Drop picked runs outside the period, tags or kinds of run now chosen, so
  // Apply never submits runs the drawer wouldn't offer.
  React.useEffect(() => {
    if (!picked.data) return;
    const inScope = new Set<string>(picked.data.map(run => run.id));
    const kept = selectedIds.filter(id => inScope.has(id));
    if (kept.length < selectedIds.length) onSelectedIdsChange(kept);
  }, [picked.data, selectedIds, onSelectedIdsChange]);

  const labels = new Map<string, string>([
    ...justPicked.map(run => [run.id, run.label] as const),
    ...(picked.data ?? []).map(
      run => [run.id, formatInsightsTestRunLabel(run)] as const
    ),
  ]);
  const value = selectedIds.map(id => ({
    id,
    label: labels.get(id) ?? 'Test run',
  }));

  const total = found.data?.total ?? 0;
  const helperText =
    total > options.length
      ? `${total.toLocaleString('en-GB')} runs. Search by run or test set name.`
      : undefined;

  return (
    <FilterSection title="Test Runs">
      <Autocomplete
        multiple
        filterSelectedOptions
        disableCloseOnSelect
        options={options}
        value={value}
        inputValue={input}
        onInputChange={(_event, next, reason) => {
          // MUI also resets the text when `value` is a new array, as on each render.
          if (reason !== 'reset') setInput(next);
        }}
        onChange={(_event, next) => {
          setJustPicked(next);
          onSelectedIdsChange(next.map(run => run.id));
        }}
        // The server already searched.
        filterOptions={runs => runs}
        getOptionKey={option => option.id}
        isOptionEqualToValue={(option, other) => option.id === other.id}
        loading={found.isLoading}
        noOptionsText={
          found.isError ? 'Could not load test runs' : 'No test runs found'
        }
        disabled={!endpointId}
        renderInput={params => (
          <TextField
            {...params}
            placeholder={selectedIds.length === 0 ? 'All runs' : undefined}
            helperText={helperText}
            slotProps={{
              htmlInput: { ...params.inputProps, 'aria-label': 'Test runs' },
            }}
            sx={filterDrawerTextFieldSx}
          />
        )}
      />
    </FilterSection>
  );
}
