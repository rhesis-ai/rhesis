'use client';

import React, { useId, useState } from 'react';
import {
  Alert,
  Box,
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
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { insightsSpanKeys } from '@/constants/query-keys';
import { BORDER_RADIUS, ELEVATION } from '@/styles/theme-constants';
import BandChip from '@/app/(protected)/test-runs/[identifier]/components/summary/BandChip';
import type { InsightsFilters } from '../types';
import {
  SPAN_GROUP,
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
}

function BreakdownRow({ item }: { item: SpanBreakdownItem }) {
  const decided = item.passed + item.failed;
  return (
    <Box
      component="li"
      sx={{
        display: 'flex',
        alignItems: 'center',
        gap: 1.5,
        py: 0.75,
        borderBottom: 1,
        borderColor: 'divider',
        '&:last-of-type': { borderBottom: 0 },
      }}
    >
      <Typography
        variant="body2"
        noWrap
        title={item.name}
        sx={theme => ({
          flex: 1,
          minWidth: 0,
          fontFamily: theme.typography.fontFamilyCode,
        })}
      >
        {item.name}
      </Typography>
      <Typography variant="body2" color="text.secondary" noWrap>
        {decided > 0 ? `${item.passed} of ${decided} passed` : 'None judged'}
        {item.notApplicable > 0 && ` · ${item.notApplicable} not applicable`}
      </Typography>
      <Typography
        variant="body2"
        fontWeight={600}
        noWrap
        sx={{ minWidth: theme => theme.spacing(6.5), textAlign: 'right' }}
      >
        {item.passRate === null ? '–' : `${item.passRate.toFixed(1)}%`}
      </Typography>
      <Box sx={{ minWidth: theme => theme.spacing(13.5) }}>
        <BandChip passRate={item.passRate} />
      </Box>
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
}: SpanInsightsViewProps) {
  const headingId = useId();
  const metricLabelId = useId();
  const [source, setSource] = useState<SpanSource>(SPAN_SOURCE.TESTS);
  const [groupBy, setGroupBy] = useState<SpanGroup>(SPAN_GROUP.SPAN_NAME);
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
  const items = breakdownQuery.data ?? [];
  const error = metricsQuery.error ?? breakdownQuery.error;
  const loading =
    metricsQuery.isLoading || (!!metric && breakdownQuery.isLoading);

  return (
    <Paper
      component="section"
      aria-labelledby={headingId}
      variant="outlined"
      sx={{
        mt: 3,
        p: 2.5,
        borderRadius: BORDER_RADIUS.md,
        borderColor: 'divider',
        boxShadow: ELEVATION.xs,
        display: 'flex',
        flexDirection: 'column',
        gap: 2,
      }}
    >
      <Box>
        <Typography
          id={headingId}
          variant="subtitle1"
          component="h2"
          fontWeight={600}
        >
          By span
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Where a metric judged on each tool call, retrieval or turn passes and
          fails.
        </Typography>
      </Box>

      <Box
        sx={{ display: 'flex', flexWrap: 'wrap', gap: 2, alignItems: 'center' }}
      >
        <FormControl size="small" sx={{ minWidth: theme => theme.spacing(30) }}>
          <InputLabel id={metricLabelId}>Metric</InputLabel>
          <Select
            labelId={metricLabelId}
            label="Metric"
            value={metric ?? ''}
            onChange={e => setChosenMetric(e.target.value || null)}
            disabled={metrics.length === 0}
          >
            {metrics.map(name => (
              <MenuItem key={name} value={name}>
                {name}
              </MenuItem>
            ))}
          </Select>
        </FormControl>
        <ToggleButtonGroup
          size="small"
          exclusive
          value={groupBy}
          onChange={(_, value: SpanGroup | null) => value && setGroupBy(value)}
          aria-label="Break down by"
        >
          {SPAN_GROUP_OPTIONS.map(option => (
            <ToggleButton key={option.value} value={option.value}>
              {option.label}
            </ToggleButton>
          ))}
        </ToggleButtonGroup>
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
        <Typography variant="body2" color="text.secondary">
          No metric judged single spans or turns in this scope. Set a metric to
          run on each tool call, retrieval or turn to see where it fails.
        </Typography>
      ) : items.length === 0 ? (
        <Typography variant="body2" color="text.secondary">
          No results for this metric in this scope.
        </Typography>
      ) : (
        <Box
          component="ul"
          aria-label={`${metric} by ${SPAN_GROUP_OPTIONS.find(o => o.value === groupBy)?.label.toLowerCase()}`}
          sx={{ listStyle: 'none', m: 0, p: 0 }}
        >
          {items.map(item => (
            <BreakdownRow key={item.name} item={item} />
          ))}
        </Box>
      )}
    </Paper>
  );
}
