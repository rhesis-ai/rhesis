'use client';

import * as React from 'react';
import {
  Autocomplete,
  Checkbox,
  FormControl,
  FormControlLabel,
  InputLabel,
  MenuItem,
  Select,
  TextField,
} from '@mui/material';
import { rem } from '@/styles/theme-constants';
import {
  FilterDrawerShell,
  FilterSection,
  filterDrawerSelectSx,
  filterDrawerTextFieldSx,
  useFilterDrawerDraft,
} from '@/components/common/FilterDrawer';
import { Endpoint } from '@/utils/api-client/interfaces/endpoint';
import { EntityType } from '@/types/entity-type';
import { useStatuses, useTags } from '@/hooks/useLookups';
import {
  cleanRunTags,
  DEFAULT_INSIGHTS_TIME_RANGE,
  InsightsFilters,
  InsightsTimeRange,
} from '../types';
import {
  checkedIdsFromOptionalFilter,
  idsFromCheckedSelectionOptional,
  InsightsRequirementOption,
  isOptionalFilterActive,
  isRunFilterActive,
} from '../utils/insights-filter-utils';
import { useRequirementImpacts } from '@/app/(protected)/requirements/components/requirement-lookups';
import InsightsImpactFilterSection from './InsightsImpactFilterSection';
import InsightsRequirementFilterSection from './InsightsRequirementFilterSection';
import InsightsSpanSourceFilterSection from './InsightsSpanSourceFilterSection';
import InsightsStatusFilterSection from './InsightsStatusFilterSection';
import InsightsTestRunFilterSection from './InsightsTestRunFilterSection';
import InsightsTimeRangeFilterSection from './InsightsTimeRangeFilterSection';
import { SPAN_SOURCE, type SpanSource } from '../utils/span-insights';

export type InsightsDrawerFilters = Pick<
  InsightsFilters,
  | 'endpointId'
  | 'requirementIds'
  | 'impactIds'
  | 'statusIds'
  | 'timeRange'
  | 'testRunIds'
  | 'includeExperiments'
  | 'includeDevRuns'
  | 'runTags'
>;

export const EMPTY_INSIGHTS_DRAWER_FILTERS: InsightsDrawerFilters = {
  endpointId: '',
  requirementIds: null,
  impactIds: null,
  statusIds: null,
  timeRange: DEFAULT_INSIGHTS_TIME_RANGE,
  testRunIds: [],
  includeExperiments: false,
  includeDevRuns: false,
  runTags: [],
};

/**
 * Which sections the drawer offers. The by-span view queries the `metric_unit`
 * entity, which `buildSpanInsightsQueries` narrows by endpoint, time range,
 * picked runs and development runs only, so the rest would be controls that change
 * nothing. Keep this in step with `sourceFilters` there.
 */
export type InsightsFilterScope = 'requirements' | 'spans';

/** The sections only the requirement view filters by. */
function countRequirementOnlyFilters(f: InsightsDrawerFilters): number {
  let count = 0;
  if (isOptionalFilterActive(f.requirementIds)) {
    count += 1;
  }
  if (isOptionalFilterActive(f.impactIds)) {
    count += 1;
  }
  if (isOptionalFilterActive(f.statusIds)) {
    count += 1;
  }
  if (f.includeExperiments) {
    count += 1;
  }
  if (f.runTags.length > 0) {
    count += 1;
  }
  return count;
}

export function countActiveInsightsDrawerFilters(
  f: InsightsDrawerFilters,
  scope: InsightsFilterScope = 'requirements'
): number {
  let count = f.endpointId !== '' ? 1 : 0;
  if (isRunFilterActive(f)) {
    count += 1;
  }
  if (f.includeDevRuns) {
    count += 1;
  }
  if (scope === 'requirements') {
    count += countRequirementOnlyFilters(f);
  }
  return count;
}

export function hasActiveInsightsDrawerFilters(
  f: InsightsDrawerFilters,
  scope: InsightsFilterScope = 'requirements'
): boolean {
  return countActiveInsightsDrawerFilters(f, scope) > 0;
}

const selectSx = filterDrawerSelectSx;

const runCheckboxSx = {
  p: '9px',
  mr: 0,
  '& .MuiSvgIcon-root': {
    fontSize: rem(20),
  },
} as const;

function IncludeRunsCheckbox({
  label,
  checked,
  disabled,
  onChange,
}: {
  label: string;
  checked: boolean;
  disabled: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <FormControlLabel
      disabled={disabled}
      label={label}
      control={
        <Checkbox
          checked={checked}
          onChange={e => onChange(e.target.checked)}
          sx={runCheckboxSx}
        />
      }
      slotProps={{
        typography: {
          sx: {
            fontSize: rem(14),
            lineHeight: rem(22),
            color: theme => theme.palette.greyscale.title,
          },
        },
      }}
      sx={{ display: 'flex', ml: 0 }}
    />
  );
}

interface InsightsFilterDrawerProps {
  open: boolean;
  onClose: () => void;
  filters: InsightsDrawerFilters;
  projectEndpoints: Endpoint[];
  endpointsLoading: boolean;
  requirementOptions: InsightsRequirementOption[];
  onApply: (filters: InsightsDrawerFilters) => void;
  /** Which sections apply to the view behind the drawer. */
  scope?: InsightsFilterScope;
  /** The by-span view's source; only read when scope is 'spans'. */
  spanSource?: SpanSource;
  onSpanSourceChange?: (source: SpanSource) => void;
}

export default function InsightsFilterDrawer({
  open,
  onClose,
  filters,
  projectEndpoints,
  endpointsLoading,
  requirementOptions,
  onApply,
  scope = 'requirements',
  spanSource,
  onSpanSourceChange,
}: InsightsFilterDrawerProps) {
  // Held as a draft, so Apply commits it and Reset drops it, like the rest.
  const [sourceDraft, setSourceDraft] = React.useState<SpanSource>(
    spanSource ?? SPAN_SOURCE.BOTH
  );
  React.useEffect(() => {
    if (open) setSourceDraft(spanSource ?? SPAN_SOURCE.BOTH);
  }, [open, spanSource]);

  const { draft, setDraft, handleReset, handleApply } = useFilterDrawerDraft(
    open,
    filters,
    EMPTY_INSIGHTS_DRAWER_FILTERS,
    onApply,
    onClose
  );

  const { data: statuses = [] } = useStatuses(EntityType.TEST_RESULT, open);
  const { data: impactOptions = [] } = useRequirementImpacts(open);
  const { data: runTagLookups, isLoading: runTagsLoading } = useTags(
    open,
    EntityType.TEST_RUN
  );
  const runTagOptions = React.useMemo(
    () => cleanRunTags((runTagLookups ?? []).map(tag => tag.name)),
    [runTagLookups]
  );

  const allRequirementIds = React.useMemo(
    () => requirementOptions.map(option => option.id),
    [requirementOptions]
  );

  const allImpactIds = React.useMemo(
    () => impactOptions.map(option => String(option.id)),
    [impactOptions]
  );

  const allStatusIds = React.useMemo(
    () => statuses.map(option => option.id),
    [statuses]
  );

  const checkedRequirementIds = React.useMemo(
    () => checkedIdsFromOptionalFilter(allRequirementIds, draft.requirementIds),
    [allRequirementIds, draft.requirementIds]
  );

  const checkedStatusIds = React.useMemo(
    () => checkedIdsFromOptionalFilter(allStatusIds, draft.statusIds),
    [allStatusIds, draft.statusIds]
  );

  const checkedImpactIds = React.useMemo(
    () => checkedIdsFromOptionalFilter(allImpactIds, draft.impactIds),
    [allImpactIds, draft.impactIds]
  );

  const handleCheckedRequirementIdsChange = React.useCallback(
    (checkedIds: string[]) => {
      setDraft(prev => ({
        ...prev,
        requirementIds: idsFromCheckedSelectionOptional(
          allRequirementIds,
          checkedIds
        ),
      }));
    },
    [allRequirementIds, setDraft]
  );

  const handleTestRunIdsChange = React.useCallback(
    (testRunIds: string[]) => {
      setDraft(prev => ({ ...prev, testRunIds }));
    },
    [setDraft]
  );

  const handleCheckedStatusIdsChange = React.useCallback(
    (checkedIds: string[]) => {
      setDraft(prev => ({
        ...prev,
        statusIds: idsFromCheckedSelectionOptional(allStatusIds, checkedIds),
      }));
    },
    [allStatusIds, setDraft]
  );

  const handleCheckedImpactIdsChange = React.useCallback(
    (checkedIds: string[]) => {
      setDraft(prev => ({
        ...prev,
        impactIds: idsFromCheckedSelectionOptional(allImpactIds, checkedIds),
      }));
    },
    [allImpactIds, setDraft]
  );

  const handleTimeRangeChange = React.useCallback(
    (timeRange: InsightsTimeRange) => {
      setDraft(prev => ({ ...prev, timeRange }));
    },
    [setDraft]
  );

  const handleEndpointChange = React.useCallback(
    (endpointId: string) => {
      setDraft(prev => ({
        ...prev,
        endpointId,
        testRunIds: [],
        timeRange: DEFAULT_INSIGHTS_TIME_RANGE,
      }));
    },
    [setDraft]
  );

  return (
    <FilterDrawerShell
      open={open}
      onClose={onClose}
      onReset={() => {
        setSourceDraft(SPAN_SOURCE.BOTH);
        handleReset();
      }}
      onApply={() => {
        if (sourceDraft !== spanSource) onSpanSourceChange?.(sourceDraft);
        handleApply();
      }}
    >
      <FilterSection title="Endpoint">
        <FormControl
          fullWidth
          size="small"
          disabled={endpointsLoading || projectEndpoints.length === 0}
        >
          <InputLabel id="insights-filter-endpoint-label">Endpoint</InputLabel>
          <Select
            labelId="insights-filter-endpoint-label"
            value={draft.endpointId || ''}
            label="Endpoint"
            onChange={e => handleEndpointChange(e.target.value)}
            sx={selectSx}
          >
            {projectEndpoints.map(endpoint => (
              <MenuItem key={endpoint.id} value={endpoint.id}>
                {endpoint.name}
              </MenuItem>
            ))}
          </Select>
        </FormControl>
      </FilterSection>

      <InsightsTimeRangeFilterSection
        timeRange={draft.timeRange}
        onTimeRangeChange={handleTimeRangeChange}
        disabled={!draft.endpointId}
      />

      <InsightsTestRunFilterSection
        open={open}
        selectedIds={draft.testRunIds}
        onSelectedIdsChange={handleTestRunIdsChange}
        endpointId={draft.endpointId}
        timeRange={draft.timeRange}
        includeExperiments={draft.includeExperiments}
        includeDevRuns={draft.includeDevRuns}
        runTags={draft.runTags}
      />

      <FilterSection title="Other runs">
        {scope === 'requirements' && (
          <IncludeRunsCheckbox
            label="Include experiment runs"
            checked={draft.includeExperiments}
            disabled={!draft.endpointId}
            onChange={includeExperiments =>
              setDraft(prev => ({ ...prev, includeExperiments }))
            }
          />
        )}
        <IncludeRunsCheckbox
          label="Include development runs"
          checked={draft.includeDevRuns}
          disabled={
            !draft.endpointId ||
            (scope === 'spans' && sourceDraft === SPAN_SOURCE.PRODUCTION)
          }
          onChange={includeDevRuns =>
            setDraft(prev => ({ ...prev, includeDevRuns }))
          }
        />
      </FilterSection>

      {scope === 'spans' && spanSource && onSpanSourceChange && (
        <InsightsSpanSourceFilterSection
          source={sourceDraft}
          onSourceChange={setSourceDraft}
        />
      )}

      {scope === 'requirements' && (
        <>
          <InsightsImpactFilterSection
            options={impactOptions}
            checkedIds={checkedImpactIds}
            onCheckedIdsChange={handleCheckedImpactIdsChange}
          />

          <InsightsRequirementFilterSection
            options={requirementOptions}
            checkedIds={checkedRequirementIds}
            onCheckedIdsChange={handleCheckedRequirementIdsChange}
          />

          <InsightsStatusFilterSection
            options={statuses}
            checkedIds={checkedStatusIds}
            onCheckedIdsChange={handleCheckedStatusIdsChange}
          />
        </>
      )}

      {scope === 'requirements' && (
        <FilterSection title="Run Tag">
          <Autocomplete
            multiple
            filterSelectedOptions
            options={runTagOptions}
            value={draft.runTags}
            loading={runTagsLoading}
            disabled={!draft.endpointId}
            onChange={(_, value) =>
              setDraft(prev => ({ ...prev, runTags: cleanRunTags(value) }))
            }
            renderInput={params => (
              <TextField
                {...params}
                placeholder={draft.runTags.length === 0 ? 'Any tag' : undefined}
                sx={filterDrawerTextFieldSx}
              />
            )}
          />
        </FilterSection>
      )}
    </FilterDrawerShell>
  );
}
