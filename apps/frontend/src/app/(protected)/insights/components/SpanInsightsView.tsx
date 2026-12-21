'use client';

import React, { useId, useState } from 'react';
import {
  Alert,
  Box,
  Chip,
  CircularProgress,
  FormControl,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from '@mui/material';
import { useQuery } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import SectionEmptyState from '@/components/common/SectionEmptyState';
import { AccountTreeIcon } from '@/components/icons';
import { insightsSpanKeys } from '@/constants/query-keys';
import { getReviewBand } from '@/constants/outcomes';
import type { InsightsFilters } from '../types';
import {
  SPAN_GROUP_OPTIONS,
  SPAN_SOURCE,
  SPAN_SOURCE_OPTIONS,
  buildSpanInsightsQueries,
  spanBreakdownItems,
  spanMetricNames,
  type SpanBreakdownItem,
  type SpanGroup,
  type SpanSource,
} from '../utils/span-insights';

interface SpanInsightsViewProps {
  filters: InsightsFilters;
  /** Off while the page is a skeleton or the user can't read results. */
  enabled?: boolean;
  /** The dimension to break the metric down by; owned by the page's toolbar. */
  groupBy: SpanGroup;
  /** Narrows the listed groups by name, as the requirement view's search does. */
  searchQuery?: string;
}

/** Three across, as the requirement cards are, and one across on a narrow screen. */
const SPAN_GRID_COLUMNS = {
  xs: '1fr',
  md: '1fr 1fr 1fr',
} as const;

/** One group's card, laid out like a requirement's: name, counts, then the band. */
function BreakdownCard({ item }: { item: SpanBreakdownItem }) {
  const decided = item.passed + item.failed;
  const passRate = item.passRate;
  const counts =
    decided > 0 ? `${item.passed} of ${decided} passed` : 'None judged';

  return (
    <Box component="li" sx={{ display: 'flex', minWidth: 0 }}>
      <Paper
        variant="outlined"
        sx={{
          borderRadius: 2,
          width: '100%',
          display: 'flex',
          alignItems: 'flex-start',
          gap: 0.5,
          p: 2,
        }}
      >
        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Typography
            variant="subtitle1"
            fontWeight={700}
            title={item.name}
            sx={theme => ({
              lineHeight: 1.3,
              fontFamily: theme.typography.fontFamilyCode,
              display: '-webkit-box',
              WebkitLineClamp: 2,
              WebkitBoxOrient: 'vertical',
              overflow: 'hidden',
              // Span names run together without spaces, so let one break anywhere
              // rather than drive the card wider than its column.
              overflowWrap: 'anywhere',
            })}
          >
            {item.name}
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
            {counts}
            {item.notApplicable > 0 &&
              ` · ${item.notApplicable} not applicable`}
          </Typography>
        </Box>

        <Chip
          label={passRate === null ? 'None' : `${passRate.toFixed(1)}%`}
          size="small"
          color={
            passRate === null ? 'default' : getReviewBand(passRate).colorKey
          }
          variant={passRate === null ? 'outlined' : 'filled'}
          sx={{ fontWeight: 600, flexShrink: 0, cursor: 'default' }}
        />
      </Paper>
    </Box>
  );
}

/**
 * A per-span or per-turn metric broken down by span name, agent or span kind, from the
 * `metric_unit` insights entity, for test runs, production or both. It answers "which
 * tool fails this metric" where the requirement view stops at "the metric failed".
 */
export default function SpanInsightsView({
  filters,
  enabled = true,
  groupBy,
  searchQuery = '',
}: SpanInsightsViewProps) {
  const router = useRouter();
  const metricLabelId = useId();
  const [source, setSource] = useState<SpanSource>(SPAN_SOURCE.TESTS);
  const [chosenMetric, setChosenMetric] = useState<string | null>(null);

  const scope = {
    endpointId: filters.endpointId,
    timeRange: filters.timeRange,
    testRunIds: filters.testRunIds,
    source,
  };

  const metricsQuery = useQuery({
    queryKey: insightsSpanKeys.scope({ ...scope, metric: null }),
    queryFn: async () => {
      const { metrics } = buildSpanInsightsQueries({
        filters,
        source,
        groupBy,
        metric: null,
      });
      const response = await new ApiClientFactory()
        .getInsightsClient()
        .getInsightsQuery({ metrics });
      return spanMetricNames(response.metrics?.rows ?? []);
    },
    enabled,
  });
  const metrics = metricsQuery.data ?? [];
  // The chosen metric while it still has results in scope, else the first one.
  const metric =
    chosenMetric && metrics.includes(chosenMetric)
      ? chosenMetric
      : (metrics[0] ?? null);

  const breakdownQuery = useQuery({
    queryKey: insightsSpanKeys.scope({ ...scope, groupBy, metric }),
    queryFn: async () => {
      const { breakdown } = buildSpanInsightsQueries({
        filters,
        source,
        groupBy,
        metric,
      });
      const response = await new ApiClientFactory()
        .getInsightsClient()
        .getInsightsQuery({ breakdown });
      return spanBreakdownItems(response.breakdown?.rows ?? [], groupBy);
    },
    enabled: enabled && !!metric,
  });
  const allItems = breakdownQuery.data ?? [];
  const query = searchQuery.trim().toLowerCase();
  const items = query
    ? allItems.filter(item => item.name.toLowerCase().includes(query))
    : allItems;
  const error = metricsQuery.error ?? breakdownQuery.error;
  const loading =
    metricsQuery.isLoading || (!!metric && breakdownQuery.isLoading);

  return (
    <Box
      component="section"
      // The tab is the section's visible name, so there is no heading to point at.
      aria-label="By span"
      sx={{
        mt: 3,
        display: 'flex',
        flexDirection: 'column',
        gap: 2,
      }}
    >
      <Typography variant="body2" color="text.secondary">
        Where a metric judged on each tool call, retrieval or turn passes and
        fails.
      </Typography>

      <Box
        sx={{ display: 'flex', flexWrap: 'wrap', gap: 2, alignItems: 'center' }}
      >
        {metrics.length > 0 && (
          <FormControl
            size="small"
            sx={{ minWidth: theme => theme.spacing(30) }}
          >
            <InputLabel id={metricLabelId}>Metric</InputLabel>
            <Select
              labelId={metricLabelId}
              label="Metric"
              value={metric ?? ''}
              onChange={e => setChosenMetric(e.target.value || null)}
            >
              {metrics.map(name => (
                <MenuItem key={name} value={name}>
                  {name}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
        )}
        <ToggleButtonGroup
          size="small"
          exclusive
          value={source}
          onChange={(_, value: SpanSource | null) => value && setSource(value)}
          aria-label="Results from"
        >
          {SPAN_SOURCE_OPTIONS.map(option => (
            <ToggleButton key={option.value} value={option.value}>
              {option.label}
            </ToggleButton>
          ))}
        </ToggleButtonGroup>
      </Box>

      {source !== SPAN_SOURCE.TESTS && (
        <Typography variant="caption" color="text.secondary">
          Production results belong to no endpoint or test run, so only the time
          range narrows them.
        </Typography>
      )}

      {error ? (
        <Alert severity="error">Failed to load results by span.</Alert>
      ) : loading ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 3 }}>
          <CircularProgress size={24} aria-label="Loading results by span" />
        </Box>
      ) : metrics.length === 0 ? (
        <SectionEmptyState
          inset={false}
          icon={AccountTreeIcon}
          title="No metric judged single spans or turns"
          description="A metric judges a trace as a whole until its target says otherwise. Point one at each tool call, retrieval or turn, and its verdicts appear here once it has run."
          actionLabel="Go to Metrics"
          onAction={() => router.push('/metrics')}
        />
      ) : items.length === 0 ? (
        <SectionEmptyState
          inset={false}
          icon={AccountTreeIcon}
          title={
            allItems.length > 0
              ? 'Nothing matches your search'
              : 'No results for this metric in this scope'
          }
          description={
            allItems.length > 0
              ? undefined
              : 'Try another metric, another source, or a wider time range.'
          }
        />
      ) : (
        <Box
          component="ul"
          aria-label={`${metric} by ${SPAN_GROUP_OPTIONS.find(o => o.value === groupBy)?.label.toLowerCase()}`}
          sx={{
            listStyle: 'none',
            m: 0,
            p: 0,
            display: 'grid',
            gridTemplateColumns: SPAN_GRID_COLUMNS,
            gap: 1.25,
            alignItems: 'stretch',
          }}
        >
          {items.map(item => (
            <BreakdownCard key={item.name} item={item} />
          ))}
        </Box>
      )}
    </Box>
  );
}
