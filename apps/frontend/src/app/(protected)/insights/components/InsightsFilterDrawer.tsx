'use client';

import * as React from 'react';
import { useSession } from 'next-auth/react';
import {
  Autocomplete,
  Box,
  Checkbox,
  FormControl,
  InputLabel,
  MenuItem,
  Select,
  TextField,
  Typography,
} from '@mui/material';
import { rem } from '@/styles/theme-constants';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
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
  resolveInsightsTimeRange,
} from '../types';
import { fetchTestRunsForEndpoint } from '../utils/requirement-insights-utils';
import {
  checkedIdsFromFilter,
  checkedIdsFromOptionalFilter,
  formatInsightsTestRunLabel,
  idsFromCheckedSelection,
  idsFromCheckedSelectionOptional,
  InsightsRequirementOption,
  InsightsTestRunOption,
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
import {
  SIMULATION_FILTER_OPTIONS,
  SIMULATION_FILTER_TITLE,
  simulationFilterValue,
  turnCountLabel,
  sortedTurnCounts,
} from '@/constants/test-facets';
import { SPAN_SOURCE, type SpanSource } from '../utils/span-insights';

export type InsightsDrawerFilters = Pick<
  InsightsFilters,
  | 'endpointId'
  | 'requirementIds'
  | 'impactIds'
  | 'statusIds'
  | 'hasSimulation'
  | 'sentMessages'
  | 'timeRange'
  | 'testRunIds'
  | 'includeExperiments'
  | 'runTags'
>;

export const EMPTY_INSIGHTS_DRAWER_FILTERS: InsightsDrawerFilters = {
  endpointId: '',
  requirementIds: null,
  impactIds: null,
  statusIds: null,
  hasSimulation: null,
  sentMessages: null,
  timeRange: DEFAULT_INSIGHTS_TIME_RANGE,
  testRunIds: [],
  includeExperiments: false,
  runTags: [],
};

/**
 * Which sections the drawer offers. The by-span view queries the `metric_unit`
 * entity, which `buildSpanInsightsQueries` narrows by endpoint, time range and
 * explicitly picked runs only, so the rest would be controls that change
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
  if (isOptionalFilterActive(f.hasSimulation)) {
    count += 1;
  }
  if (isOptionalFilterActive(f.sentMessages)) {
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

// The values the Insights `has_simulation` filter takes.
const SIMULATION_CHOICES = SIMULATION_FILTER_OPTIONS.map(option => ({
  id: String(simulationFilterValue(option.value)),
  name: option.label,
}));
const ALL_SIMULATION_IDS = SIMULATION_CHOICES.map(option => option.id);

const experimentCheckboxSx = {
  p: '9px',
  mr: 0,
  '& .MuiSvgIcon-root': {
    fontSize: rem(20),
  },
} as const;

interface InsightsFilterDrawerProps {
  open: boolean;
  onClose: () => void;
  filters: InsightsDrawerFilters;
  projectEndpoints: Endpoint[];
  endpointsLoading: boolean;
  requirementOptions: InsightsRequirementOption[];
  /** Every count of written messages sent in the runs. */
  messageOptions?: number[];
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
  messageOptions = [],
  onApply,
  scope = 'requirements',
  spanSource,
  onSpanSourceChange,
}: InsightsFilterDrawerProps) {
  const { status } = useSession();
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

  const [testRunOptions, setTestRunOptions] = React.useState<
    InsightsTestRunOption[]
  >([]);
  const [testRunsLoading, setTestRunsLoading] = React.useState(false);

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

  const allTestRunIds = React.useMemo(
    () => testRunOptions.map(option => option.id),
    [testRunOptions]
  );

  const allStatusIds = React.useMemo(
    () => statuses.map(option => option.id),
    [statuses]
  );

  // A count the applied filter keeps stays on offer, so it can be unchecked.
  const messageCheckboxOptions = React.useMemo(
    () =>
      sortedTurnCounts([
        ...messageOptions,
        ...(filters.sentMessages ?? []).map(Number).filter(Number.isInteger),
      ]).map(count => ({ id: String(count), name: turnCountLabel(count) })),
    [messageOptions, filters.sentMessages]
  );

  const allMessageIds = React.useMemo(
    () => messageCheckboxOptions.map(option => option.id),
    [messageCheckboxOptions]
  );

  const checkedSimulationIds = React.useMemo(
    () => checkedIdsFromOptionalFilter(ALL_SIMULATION_IDS, draft.hasSimulation),
    [draft.hasSimulation]
  );

  const checkedMessageIds = React.useMemo(
    () => checkedIdsFromOptionalFilter(allMessageIds, draft.sentMessages),
    [allMessageIds, draft.sentMessages]
  );

  const checkedRequirementIds = React.useMemo(
    () => checkedIdsFromOptionalFilter(allRequirementIds, draft.requirementIds),
    [allRequirementIds, draft.requirementIds]
  );

  const checkedTestRunIds = React.useMemo(
    () => checkedIdsFromFilter(allTestRunIds, draft.testRunIds),
    [allTestRunIds, draft.testRunIds]
  );

  const checkedStatusIds = React.useMemo(
    () => checkedIdsFromOptionalFilter(allStatusIds, draft.statusIds),
    [allStatusIds, draft.statusIds]
  );

  const checkedImpactIds = React.useMemo(
    () => checkedIdsFromOptionalFilter(allImpactIds, draft.impactIds),
    [allImpactIds, draft.impactIds]
  );

  React.useEffect(() => {
    if (!open || !isAuthenticated(status) || !draft.endpointId) {
      if (!open) {
        setTestRunOptions([]);
      }
      setTestRunsLoading(false);
      return;
    }

    let cancelled = false;
    setTestRunsLoading(true);

    void (async () => {
      try {
        const allRuns = await fetchTestRunsForEndpoint(
          draft.endpointId,
          resolveInsightsTimeRange(draft.timeRange),
          undefined,
          draft.includeExperiments,
          draft.runTags
        );

        if (cancelled) return;

        const newOptions = allRuns.map(run => ({
          id: run.id,
          label: formatInsightsTestRunLabel(run),
        }));
        setTestRunOptions(newOptions);
        // Drop any previously-checked runs that fell out of the new
        // time-range window or tag, so an unchanged Apply doesn't silently submit
        // runs outside the currently displayed scope.
        setDraft(prev =>
          prev.testRunIds.length === 0
            ? prev
            : {
                ...prev,
                testRunIds: prev.testRunIds.filter(id =>
                  newOptions.some(option => option.id === id)
                ),
              }
        );
      } catch {
        if (!cancelled) {
          setTestRunOptions([]);
        }
      } finally {
        if (!cancelled) {
          setTestRunsLoading(false);
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [
    open,
    status,
    draft.endpointId,
    draft.timeRange,
    draft.includeExperiments,
    draft.runTags,
    setDraft,
  ]);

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

  const handleCheckedTestRunIdsChange = React.useCallback(
    (checkedIds: string[]) => {
      setDraft(prev => ({
        ...prev,
        testRunIds: idsFromCheckedSelection(allTestRunIds, checkedIds),
      }));
    },
    [allTestRunIds, setDraft]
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

  const handleCheckedSimulationIdsChange = React.useCallback(
    (checkedIds: string[]) => {
      setDraft(prev => ({
        ...prev,
        hasSimulation: idsFromCheckedSelectionOptional(
          ALL_SIMULATION_IDS,
          checkedIds
        ),
      }));
    },
    [setDraft]
  );

  const handleCheckedMessageIdsChange = React.useCallback(
    (checkedIds: string[]) => {
      setDraft(prev => ({
        ...prev,
        sentMessages: idsFromCheckedSelectionOptional(
          allMessageIds,
          checkedIds
        ),
      }));
    },
    [allMessageIds, setDraft]
  );

  const handleIncludeExperimentsChange = React.useCallback(
    (includeExperiments: boolean) => {
      setDraft(prev => ({ ...prev, includeExperiments }));
    },
    [setDraft]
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
        options={testRunOptions}
        checkedIds={checkedTestRunIds}
        onCheckedIdsChange={handleCheckedTestRunIdsChange}
        loading={testRunsLoading}
        disabled={!draft.endpointId}
      />

      {scope === 'requirements' && (
        <FilterSection title="Experiments">
          <Box sx={{ display: 'flex', alignItems: 'center', minHeight: 38 }}>
            <Checkbox
              checked={draft.includeExperiments}
              disabled={!draft.endpointId}
              onChange={e => handleIncludeExperimentsChange(e.target.checked)}
              sx={experimentCheckboxSx}
              inputProps={{ 'aria-label': 'Include experiment runs' }}
            />
            <Typography
              sx={{
                fontSize: rem(14),
                lineHeight: rem(22),
                color: theme => theme.palette.greyscale.title,
              }}
            >
              Include experiment runs
            </Typography>
          </Box>
        </FilterSection>
      )}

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

          <InsightsStatusFilterSection
            title={SIMULATION_FILTER_TITLE}
            options={SIMULATION_CHOICES}
            checkedIds={checkedSimulationIds}
            onCheckedIdsChange={handleCheckedSimulationIdsChange}
          />

          <InsightsStatusFilterSection
            title="Scripted turns sent"
            // One count is no choice, unless a filter on it needs undoing.
            options={
              messageCheckboxOptions.length > 1 || filters.sentMessages !== null
                ? messageCheckboxOptions
                : []
            }
            checkedIds={checkedMessageIds}
            onCheckedIdsChange={handleCheckedMessageIdsChange}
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
