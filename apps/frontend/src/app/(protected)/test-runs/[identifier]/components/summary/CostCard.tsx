'use client';

import React from 'react';
import { Box, Link } from '@mui/material';
import NextLink from 'next/link';
import KpiCard from './KpiCard';
import CostTooltip from './CostTooltip';
import ModelLabel from '@/components/common/ModelLabel';
import {
  COSTS_DOC_URL,
  costTooltip,
  formatTokenCount,
  isCostKnown,
  isPricingInProgress,
  NO_COST_DATA,
  NO_COST_DATA_TOOLTIP,
  PRICING_IN_PROGRESS,
} from '@/utils/trace-utils';
import { useCurrency } from '@/contexts/CurrencyContext';
import type { TraceMetricsResponse } from '@/utils/api-client/interfaces/telemetry';

const RESCORE_NO_USAGE_TOOLTIP =
  'This rescore reused outputs from a previous test run. No endpoint calls were made.';
const TRACE_RESCORE_NO_USAGE_TOOLTIP =
  'This rescore judged existing production traces again. No endpoint calls were made.';

/**
 * What a test run spent, and on what.
 *
 * Cost leads, because it is the figure people come to this card for; tokens and
 * the model that produced it explain it underneath. Until enrichment has
 * priced the run there is no cost to lead with, so tokens take the headline
 * instead, and once enrichment has finished without pricing anything the card
 * says so in words rather than showing a confident zero.
 */
export default function CostCard({
  usage,
  referenceTestRunId,
  rescoredTraces = false,
}: {
  usage: TraceMetricsResponse | null;
  referenceTestRunId?: string;
  /** A rescore of production traces, which has no previous run to point at. */
  rescoredTraces?: boolean;
}) {
  const { format: money } = useCurrency();

  const reuseNote = referenceTestRunId ? (
    <Box component="span" sx={{ display: 'block', mt: 0.5 }}>
      Outputs reused from{' '}
      <Link
        component={NextLink}
        href={`/test-runs/${referenceTestRunId}`}
        underline="hover"
      >
        reference run
      </Link>
      .{!usage && ' No endpoint calls were made.'}
    </Box>
  ) : (
    <Box component="span" sx={{ display: 'block', mt: 0.5 }}>
      {rescoredTraces
        ? 'Judged existing production traces again.'
        : 'Outputs reused from a previous run.'}
      {!usage && ' No endpoint calls were made.'}
    </Box>
  );

  if (!usage) {
    return (
      <KpiCard
        title="Cost"
        value={NO_COST_DATA}
        valueVariant="h6"
        valueColor="text.secondary"
        subtitle={reuseNote}
        infoTooltip={
          rescoredTraces
            ? TRACE_RESCORE_NO_USAGE_TOOLTIP
            : RESCORE_NO_USAGE_TOOLTIP
        }
      />
    );
  }

  const tokens = `${formatTokenCount(usage.total_tokens)} tokens`;
  const models = usage.models_used ?? [];

  const tooltip = (text: string) => (
    <CostTooltip
      text={text}
      inputTokens={usage.total_input_tokens}
      outputTokens={usage.total_output_tokens}
    />
  );

  if (!isCostKnown(usage)) {
    // Two different silences, and the run can tell them apart: enrichment still
    // has traces to get through, or it finished and found nothing it could
    // price. The first is worth waiting for, the second worth explaining.
    if (isPricingInProgress(usage)) {
      return (
        <KpiCard
          title="Cost"
          value={formatTokenCount(usage.total_tokens)}
          valueSuffix="tokens"
          subtitle={
            <>
              {PRICING_IN_PROGRESS}
              {referenceTestRunId && reuseNote}
            </>
          }
          infoTooltip={tooltip(costTooltip('run'))}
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
            {referenceTestRunId && reuseNote}
          </>
        }
        infoTooltip={tooltip(NO_COST_DATA_TOOLTIP)}
      />
    );
  }

  return (
    <KpiCard
      title="Cost"
      value={money(usage.total_cost_usd)}
      subtitle={
        <>
          <Box
            component="span"
            sx={{
              display: 'flex',
              // Wraps rather than clipping when the subtitle gets narrow.
              flexWrap: 'wrap',
              alignItems: 'baseline',
              columnGap: 0.5,
            }}
          >
            <Box component="span">{tokens}</Box>
            {models.length > 0 && (
              <>
                <Box component="span">·</Box>
                <ModelLabel
                  component="span"
                  truncate={false}
                  models={models}
                  providers={usage.providers_used}
                />
              </>
            )}
          </Box>
          {referenceTestRunId && reuseNote}
        </>
      }
      infoTooltip={tooltip(costTooltip('run'))}
    />
  );
}
