'use client';

import React from 'react';
import {
  Alert,
  Box,
  Chip,
  CircularProgress,
  Collapse,
  Paper,
  Typography,
} from '@mui/material';
import { useRouter } from 'next/navigation';
import SectionEmptyState from '@/components/common/SectionEmptyState';
import { AccountTreeIcon } from '@/components/icons';
import { getReviewBand } from '@/constants/outcomes';
import InsightsRateRow from './InsightsRateRow';
import InsightsSectionLabel from './InsightsSectionLabel';
import InsightsSummaryBar from './InsightsSummaryBar';
import InsightsCardRow from './InsightsCardRow';
import type { SpanInsightsData } from '../hooks/useSpanInsightsData';
import {
  SPAN_GROUP_OPTIONS,
  SPAN_SOURCE,
  isSpanRowExpandable,
  type SpanBreakdownItem,
  type SpanGroup,
  type SpanGroupItem,
  type SpanSource,
} from '../utils/span-insights';

interface SpanInsightsViewProps {
  insights: SpanInsightsData;
  /** The groups to list, after the toolbar's search, as rows of cards. */
  itemRows: SpanGroupItem[][];
  expandedRows: Set<number>;
  onRowToggle: (rowIndex: number) => void;
  /** The dimension the units are grouped by; owned by the page's toolbar. */
  groupBy: SpanGroup;
  /** Which results to count; owned by the page, set in the filter drawer. */
  source: SpanSource;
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
  expanded,
}: {
  item: SpanGroupItem;
  expanded: boolean;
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

        <Collapse in={expanded && item.metrics.length > 0} unmountOnExit>
          <Box sx={{ mt: 1.5, pt: 1.5, borderTop: 1, borderColor: 'divider' }}>
            <MetricRows items={item.metrics} />
          </Box>
        </Collapse>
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
  insights,
  itemRows,
  expandedRows,
  onRowToggle,
  groupBy,
  source,
  endpointName,
}: SpanInsightsViewProps) {
  const router = useRouter();
  const { summary, items, loading, error } = insights;
  const groupLabel = SPAN_GROUP_OPTIONS.find(
    o => o.value === groupBy
  )?.label.toLowerCase();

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
        summary={summary}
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
      ) : items.length === 0 ? (
        <SectionEmptyState
          icon={AccountTreeIcon}
          title="No metric judged single spans or turns"
          description="A metric judges a trace as a whole until its target says otherwise. Point one at each tool call, retrieval or turn, and its verdicts appear here once it has run."
          actionLabel="Go to Metrics"
          onAction={() => router.push('/metrics')}
        />
      ) : itemRows.length === 0 ? (
        <SectionEmptyState
          icon={AccountTreeIcon}
          title="Nothing matches your search"
        />
      ) : (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
          {itemRows.map((row, rowIndex) => (
            <InsightsCardRow
              key={row[0].name}
              canExpand={isSpanRowExpandable(row)}
              expanded={expandedRows.has(rowIndex)}
              onToggle={() => onRowToggle(rowIndex)}
              listLabel={`By ${groupLabel}, row ${rowIndex + 1}`}
            >
              {row.map(item => (
                <BreakdownCard
                  key={item.name}
                  item={item}
                  expanded={expandedRows.has(rowIndex)}
                />
              ))}
            </InsightsCardRow>
          ))}
        </Box>
      )}
    </Box>
  );
}
