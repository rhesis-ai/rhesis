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

export default function CostCard({
  usage,
  referenceTestRunId,
}: {
  usage: TraceMetricsResponse;
  referenceTestRunId?: string;
}) {
  const { format: money } = useCurrency();
  const tokens = `${formatTokenCount(usage.total_tokens)} tokens`;
  const models = usage.models_used ?? [];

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
      .
    </Box>
  ) : null;

  const tooltip = (text: string) => (
    <CostTooltip
      text={text}
      inputTokens={usage.total_input_tokens}
      outputTokens={usage.total_output_tokens}
    />
  );

  if (!isCostKnown(usage)) {
    if (isPricingInProgress(usage)) {
      return (
        <KpiCard
          title="Cost"
          value={formatTokenCount(usage.total_tokens)}
          valueSuffix="tokens"
          subtitle={
            <>
              {PRICING_IN_PROGRESS}
              {reuseNote}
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
            {reuseNote}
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
          {reuseNote}
        </>
      }
      infoTooltip={tooltip(costTooltip('run'))}
    />
  );
}
