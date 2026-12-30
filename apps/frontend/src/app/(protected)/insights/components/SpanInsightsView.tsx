'use client';

import React from 'react';
import {
  Alert,
  Box,
  Chip,
  CircularProgress,
  Paper,
  Typography,
} from '@mui/material';
import { useQuery } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import SectionEmptyState from '@/components/common/SectionEmptyState';
import { AccountTreeIcon } from '@/components/icons';
import { insightsSpanKeys } from '@/constants/query-keys';
import { getReviewBand } from '@/constants/outcomes';
import InsightsRateRow from './InsightsRateRow';
import InsightsSectionLabel from './InsightsSectionLabel';
import InsightsSummaryBar from './InsightsSummaryBar';
import { INSIGHTS_GRID_COLUMNS } from './insights-grid';
import type { InsightsFilters } from '../types';
import {
  SPAN_GROUP_OPTIONS,
  SPAN_SOURCE,
  buildSpanInsightsQueries,
  spanBreakdownItems,
  spanMetricsByGroup,
  spanSummaryStats,
  type SpanBreakdownItem,
  type SpanGroup,
  type SpanSource,
} from '../utils/span-insights';

interface SpanInsightsViewProps {
  filters: InsightsFilters;
  /** Off while the page is a skeleton or the user can't read results. */
  enabled?: boolean;
  /** The dimension the units are grouped by; owned by the page's toolbar. */
  groupBy: SpanGroup;
  /** Which results to count; owned by the page, set in the filter drawer. */
  source: SpanSource;
  /** Narrows the listed groups by name, as the requirement view's search does. */
  searchQuery?: string;
  /** Named beside the rate, as the requirement view does; test runs only. */
  endpointName?: string;
}

/** A group's metrics, the way a requirement card lists the metrics that judged it. */
function MetricRows({ items }: { items: SpanBreakdownItem[] }) {
  return (
    <Box>
      <InsightsSectionLabel>Metrics</InsightsSectionLabel>
      <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
        {items.map(metric => (
          <InsightsRateRow
            key={metric.name}
            name={metric.name}
            passRate={metric.passRate}
          />
        ))}
      </Box>
    </Box>
  );
}

/** One group's card, laid out like a requirement's: name, counts, band, then its metrics. */
function BreakdownCard({
  item,
  metrics,
}: {
  item: SpanBreakdownItem;
  metrics: SpanBreakdownItem[];
}) {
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
          flexDirection: 'column',
          p: 2,
        }}
      >
        <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 0.5 }}>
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
            label={passRate === null ? 'None' : `${passRate.toFixed(0)}%`}
            size="small"
            color={
              passRate === null ? 'default' : getReviewBand(passRate).colorKey
            }
            variant={passRate === null ? 'outlined' : 'filled'}
            sx={{ fontWeight: 600, flexShrink: 0, cursor: 'default' }}
          />
        </Box>

        {metrics.length > 0 && (
          <Box sx={{ mt: 1.5, pt: 1.5, borderTop: 1, borderColor: 'divider' }}>
            <MetricRows items={metrics} />
          </Box>
        )}
      </Paper>
    </Box>
  );
}

/**
 * Per-span and per-turn verdicts from the `metric_unit` insights entity, grouped by span
 * name, agent or span kind, for test runs, production or both. Each card lists the metrics
 * that judged its group, so it answers "which tool fails, and on which metric", where the
 * requirement view stops at "the metric failed".
 */
export default function SpanInsightsView({
  filters,
  enabled = true,
  groupBy,
  source,
  searchQuery = '',
  endpointName,
}: SpanInsightsViewProps) {
  const router = useRouter();

  const insightsQuery = useQuery({
    queryKey: insightsSpanKeys.scope({
      endpointId: filters.endpointId,
      timeRange: filters.timeRange,
      testRunIds: filters.testRunIds,
      testSetIds: filters.testSetIds,
      environments: filters.environments,
      source,
      groupBy,
    }),
    queryFn: async () => {
      const response = await new ApiClientFactory()
        .getInsightsClient()
        .getInsightsQuery(
          buildSpanInsightsQueries({ filters, source, groupBy })
        );
      return {
        summary: spanSummaryStats(response.summary?.rows ?? []),
        items: spanBreakdownItems(response.breakdown?.rows ?? [], groupBy),
        metrics: spanMetricsByGroup(response.metrics?.rows ?? [], groupBy),
      };
    },
    enabled,
  });

  const allItems = insightsQuery.data?.items ?? [];
  const metricsByGroup: Map<string, SpanBreakdownItem[]> =
    insightsQuery.data?.metrics ?? new Map();
  const query = searchQuery.trim().toLowerCase();
  const items = query
    ? allItems.filter(item => item.name.toLowerCase().includes(query))
    : allItems;
  const error = insightsQuery.error;
  const loading = insightsQuery.isLoading;

  return (
    <Box
      component="section"
      // The tab is the section's visible name, so there is no heading to point at.
      aria-label="By span"
      // Spacing matches RequirementInsightsView, so both tabs sit the same way
      // under the toolbar they share.
      sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}
    >
      <InsightsSummaryBar
        summary={insightsQuery.data?.summary ?? null}
        loading={loading}
        // One row per metric judging one span or turn, so "verdicts", not results.
        noun="verdicts"
        endpointName={source === SPAN_SOURCE.TESTS ? endpointName : undefined}
      />

      {error ? (
        <Alert severity="error">Failed to load results by span.</Alert>
      ) : loading ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 3 }}>
          <CircularProgress size={24} aria-label="Loading results by span" />
        </Box>
      ) : allItems.length === 0 ? (
        <SectionEmptyState
          icon={AccountTreeIcon}
          title="No metric judged single spans or turns"
          description="A metric judges a trace as a whole until its target says otherwise. Point one at each tool call, retrieval or turn, and its verdicts appear here once it has run."
          actionLabel="Go to Metrics"
          onAction={() => router.push('/metrics')}
        />
      ) : items.length === 0 ? (
        <SectionEmptyState
          icon={AccountTreeIcon}
          title="Nothing matches your search"
        />
      ) : (
        <Box
          component="ul"
          aria-label={`By ${SPAN_GROUP_OPTIONS.find(o => o.value === groupBy)?.label.toLowerCase()}`}
          sx={{
            listStyle: 'none',
            m: 0,
            p: 0,
            display: 'grid',
            gridTemplateColumns: INSIGHTS_GRID_COLUMNS,
            gap: 1.25,
            alignItems: 'stretch',
          }}
        >
          {items.map(item => (
            <BreakdownCard
              key={item.name}
              item={item}
              metrics={metricsByGroup.get(item.name) ?? []}
            />
          ))}
        </Box>
      )}
    </Box>
  );
}
