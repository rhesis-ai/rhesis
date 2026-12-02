'use client';

import { useEffect, useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { traceKeys } from '@/constants/query-keys';
import type { TraceTimeRange } from './trace-filter-params';
import { Box, Grid, Link, Typography } from '@mui/material';
import KpiCard from '../../test-runs/[identifier]/components/summary/KpiCard';
import CostTooltip from '../../test-runs/[identifier]/components/summary/CostTooltip';
import ModelLabel from '@/components/common/ModelLabel';
import { spanTypeLabel } from '@/constants/span-types';
import { useCurrency } from '@/contexts/CurrencyContext';
import {
  SkeletonMode,
  useSkeletonMode,
} from '@/components/loading/SkeletonMode';
import { TextPlaceholder } from '@/components/loading/TextPlaceholder';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { TraceMetricsResponse } from '@/utils/api-client/interfaces/telemetry';
import {
  COSTS_DOC_URL,
  costTooltip,
  type CostScope,
  formatTokenCount,
  hasTracedUsage,
  isCostKnown,
  isPricingInProgress,
  NO_COST_DATA,
  NO_COST_DATA_TOOLTIP,
  PRICING_IN_PROGRESS,
} from '@/utils/trace-utils';

const TRACE_METRICS_STALE_MS = 60_000;
/** The time range whose timestamps the user typed, so they key the cache. */
const CUSTOM_TIME_RANGE: TraceTimeRange = 'custom';

interface TraceMetricsSummaryProps {
  projectId: string | null;
  /** Narrows the totals to one test run, for the Traces tab inside a run. */
  testRunId?: string;
  environment?: string;
  /** The range's name ("7d"); a named range keys the cache, not its timestamps. */
  timeRange?: TraceTimeRange;
  startTimeAfter?: string;
  startTimeBefore?: string;
  /**
   * True when a filter the metrics endpoint cannot honor is active (endpoint,
   * trace source, evaluation status, search, ...). The tiles then cover more
   * traces than the table lists, and say so rather than appearing to disagree.
   */
  hasUnsupportedFilters?: boolean;
  /** Bumped by the refresh control, to re-fetch alongside the table. */
  refreshTrigger?: number;
  /** Which screen the tiles sit on, for how the Cost tooltip words its scope. */
  costScope?: CostScope;
}

/**
 * Project-level totals above the traces table, cached per scope. A relative time range
 * ("last 7 days") is keyed by its name, so its moving timestamps don't refetch it.
 */
export default function TraceMetricsSummary({
  projectId,
  testRunId,
  environment,
  timeRange,
  startTimeAfter,
  startTimeBefore,
  hasUnsupportedFilters = false,
  refreshTrigger,
  costScope = 'project',
}: TraceMetricsSummaryProps) {
  const skeleton = useSkeletonMode();
  const range =
    timeRange && timeRange !== CUSTOM_TIME_RANGE
      ? timeRange
      : `${startTimeAfter ?? ''}..${startTimeBefore ?? ''}`;
  const query = useQuery<TraceMetricsResponse | null>({
    queryKey: traceKeys.metrics(
      projectId ?? '',
      testRunId ?? '',
      environment ?? '',
      range
    ),
    queryFn: async () => {
      try {
        return await new ApiClientFactory(undefined, projectId ?? undefined)
          .getTelemetryClient()
          .getMetrics({
            project_id: projectId as string,
            ...(testRunId ? { test_run_id: testRunId } : {}),
            ...(environment ? { environment } : {}),
            ...(startTimeAfter ? { start_time_after: startTimeAfter } : {}),
            ...(startTimeBefore ? { start_time_before: startTimeBefore } : {}),
          });
      } catch {
        // The tiles are supplementary; a failure here must not take the table
        // down with it, and the table surfaces its own errors.
        return null;
      }
    },
    enabled: !skeleton && !!projectId,
    // Totals move as traces arrive; within a minute a revisit reuses them.
    staleTime: TRACE_METRICS_STALE_MS,
  });

  // The refresh control re-reads the same scope, keeping its figures on screen.
  const { refetch } = query;
  const lastRefresh = useRef(refreshTrigger);
  useEffect(() => {
    if (lastRefresh.current === refreshTrigger) return;
    lastRefresh.current = refreshTrigger;
    if (projectId) void refetch();
  }, [refreshTrigger, projectId, refetch]);

  const metrics = projectId ? (query.data ?? null) : null;
  // Until the scope's first answer the tiles keep their placeholders.
  const answered = !projectId || query.isFetched;

  if (skeleton || !answered) return <TraceMetricsSkeleton />;

  // Held back for a scope that has traced nothing: the table below says so in
  // its own empty state, and four tiles of zero say it less well.
  if (!metrics || !hasTracedUsage(metrics)) {
    return null;
  }

  const scope = hasUnsupportedFilters
    ? 'Whole project, not narrowed by the active filters'
    : undefined;

  // Busiest first, which is the order a reader wants, and stable: the endpoint
  // groups without an ORDER BY, so the keys arrive in whatever order the
  // database produced them and the tooltip would otherwise reshuffle itself.
  const spanTypes: SpanTypeCount[] = Object.entries(
    metrics.operation_breakdown ?? {}
  )
    .map(([type, count]) => ({ type, label: spanTypeLabel(type), count }))
    .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));
  const errorSpans = metrics.error_spans;
  // From the counts rather than the rounded rate, and capped below 100 while
  // any span failed: rounding alone put "1 error · 100% ok" on screen for
  // every scope past 199 spans, a sentence that argues with itself. Capping
  // rather than flooring keeps 98.7% reading as 99 rather than 98.
  const okShare = metrics.total_spans
    ? Math.min(
        errorSpans > 0 ? 99 : 100,
        Math.round(
          ((metrics.total_spans - errorSpans) / metrics.total_spans) * 100
        )
      )
    : 100;
  const models = metrics.models_used ?? [];
  const providers = metrics.providers_used ?? [];

  return (
    <Box sx={{ mb: 3 }}>
      <Grid container spacing={3}>
        <Grid size={{ xs: 12, sm: 6, md: 3 }}>
          <KpiCard
            title="Traces"
            value={metrics.total_traces.toLocaleString()}
            subtitle={
              spanTypes.length > 0
                ? `${spanTypes.length} ${
                    spanTypes.length === 1 ? 'span type' : 'span types'
                  }`
                : scope
            }
            infoTooltip={
              spanTypes.length > 0 ? (
                <SpanTypesTooltip items={spanTypes} />
              ) : undefined
            }
          />
        </Grid>
        <Grid size={{ xs: 12, sm: 6, md: 3 }}>
          <KpiCard
            title="Spans"
            value={metrics.total_spans.toLocaleString()}
            subtitle={
              errorSpans > 0
                ? `${errorSpans.toLocaleString()} ${
                    errorSpans === 1 ? 'error' : 'errors'
                  } \u00b7 ${okShare}% ok`
                : 'No errors'
            }
          />
        </Grid>
        <Grid size={{ xs: 12, sm: 6, md: 3 }}>
          <CostTile metrics={metrics} scope={costScope} />
        </Grid>
        <Grid size={{ xs: 12, sm: 6, md: 3 }}>
          <KpiCard
            title="Models"
            value={models.length.toLocaleString()}
            valueSuffix={models.length === 1 ? 'model' : 'models'}
            // Names them rather than counting the providers too: a count of
            // providers says less than the model that produced the spend, and
            // the label carries the provider anyway as its prefix.
            subtitle={
              models.length > 0 ? (
                <ModelLabel
                  component="span"
                  truncate={false}
                  models={models}
                  providers={providers}
                />
              ) : undefined
            }
          />
        </Grid>
      </Grid>
      {hasUnsupportedFilters && (
        <Typography
          variant="caption"
          color="text.secondary"
          sx={{ display: 'block', mt: 1 }}
        >
          Totals cover the whole project for the selected environment and time
          range. The table below is narrowed further by the active filters.
        </Typography>
      )}
    </Box>
  );
}

const TILE_TITLES = ['Traces', 'Spans', 'Cost', 'Models'];

/** The four tiles as placeholders, in the loading view and until the first
 *  figures arrive on the page. */
function TraceMetricsSkeleton() {
  return (
    <SkeletonMode>
      <Box sx={{ mb: 3 }} aria-hidden>
        <Grid container spacing={3}>
          {TILE_TITLES.map(title => (
            <Grid key={title} size={{ xs: 12, sm: 6, md: 3 }}>
              <KpiCard
                title={title}
                // Blank: KpiCard draws its own value placeholder in skeleton mode.
                value=""
                subtitle={<TextPlaceholder />}
              />
            </Grid>
          ))}
        </Grid>
      </Box>
    </SkeletonMode>
  );
}

interface SpanTypeCount {
  type: string;
  label: string;
  count: number;
}

/** The Traces tile's (i): span counts per type, laid out like CostTooltip. */
function SpanTypesTooltip({ items }: { items: SpanTypeCount[] }) {
  return (
    <>
      <Box component="span" sx={{ display: 'block', mb: 0.5 }}>
        Spans in this scope, by type.
      </Box>
      {items.map(({ type, label, count }) => (
        <Box
          key={type}
          component="span"
          data-testid="span-type-row"
          sx={{
            display: 'flex',
            justifyContent: 'space-between',
            gap: 2,
            fontVariantNumeric: 'tabular-nums',
          }}
        >
          <span>{label}</span>
          <span>{count.toLocaleString()}</span>
        </Box>
      ))}
    </>
  );
}

/**
 * What the scope spent. Cost leads where it is known; where it is not, tokens
 * lead and the tile says which kind of silence it is -- the same rule and the
 * same words as the test run summary card, which reads its copy from the same
 * constants in trace-utils. Only the (i) explanation differs, by `scope`.
 */
function CostTile({
  metrics,
  scope,
}: {
  metrics: TraceMetricsResponse;
  scope: CostScope;
}) {
  const { format: money } = useCurrency();
  const tokens = `${formatTokenCount(metrics.total_tokens)} tokens`;
  const tooltip = (text: string) => (
    <CostTooltip
      text={text}
      inputTokens={metrics.total_input_tokens}
      outputTokens={metrics.total_output_tokens}
    />
  );

  if (!isCostKnown(metrics)) {
    if (isPricingInProgress(metrics)) {
      return (
        <KpiCard
          title="Cost"
          value={formatTokenCount(metrics.total_tokens)}
          valueSuffix="tokens"
          subtitle={PRICING_IN_PROGRESS}
          infoTooltip={tooltip(costTooltip(scope))}
        />
      );
    }

    return (
      <KpiCard
        title="Cost"
        value={NO_COST_DATA}
        valueVariant="h6"
        valueColor="text.secondary"
        subtitle={
          <>
            {tokens} &middot;{' '}
            <Link
              href={COSTS_DOC_URL}
              target="_blank"
              rel="noopener noreferrer"
              underline="hover"
            >
              Why?
            </Link>
          </>
        }
        infoTooltip={tooltip(NO_COST_DATA_TOOLTIP)}
      />
    );
  }

  return (
    <KpiCard
      title="Cost"
      value={money(metrics.total_cost_usd)}
      subtitle={tokens}
      infoTooltip={tooltip(costTooltip(scope))}
    />
  );
}
