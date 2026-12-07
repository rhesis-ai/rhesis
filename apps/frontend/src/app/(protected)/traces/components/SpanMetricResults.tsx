'use client';

import React from 'react';
import { Box, Chip, Link, Typography } from '@mui/material';
import ResultVerdictIcon, {
  NeutralVerdictText,
} from '@/components/common/ResultVerdictIcon';
import {
  RESULT_LEVEL,
  RESULT_SOURCE,
  RESULT_VERDICT,
  type ResultSource,
} from '@/constants/metric-results';
import type { StoredMetricResult } from '@/utils/api-client/interfaces/metric-results';
import CarriedReviewIndicator from '@/components/annotations/CarriedReviewIndicator';
import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';
import {
  measuredText,
  passedOfDecided,
  scoreValueText,
} from '@/utils/result-checks';

const SOURCE_LABEL: Record<ResultSource, string> = {
  [RESULT_SOURCE.TEST]: 'Test run',
  [RESULT_SOURCE.TRACE]: 'Production',
};

/** The units judged on one span. */
export interface SpanResultGroup {
  span: SpanNode;
  results: StoredMetricResult[];
}

/** The units judged on this span itself. A metric's combined result is shown above. */
function unitsOn(span: SpanNode): StoredMetricResult[] {
  return (span.metric_results ?? []).filter(
    r =>
      r.level === RESULT_LEVEL.UNIT &&
      (r.unit_span_id == null || r.unit_span_id === span.span_id)
  );
}

/**
 * The span's own units first, then those of every span under it, depth first, each
 * span once. A parent agent span so lists what judged the steps inside it.
 */
export function spanResultGroups(span: SpanNode): SpanResultGroup[] {
  const groups: SpanResultGroup[] = [];
  const visit = (node: SpanNode) => {
    const results = unitsOn(node);
    if (results.length > 0) groups.push({ span: node, results });
    (node.children ?? []).forEach(visit);
  };
  visit(span);
  return groups;
}

function ResultRow({
  result,
  targetHints,
}: {
  result: StoredMetricResult;
  targetHints?: Record<string, string>;
}) {
  const score = scoreValueText(result.score ?? result.score_label);
  const measured = measuredText(result.measured, result.expected);
  const details = [score && `Score ${score}`, measured].filter(Boolean);
  const hint =
    result.verdict === RESULT_VERDICT.NOT_APPLICABLE && result.target
      ? targetHints?.[result.target]
      : undefined;
  return (
    <Box component="li" sx={{ display: 'flex', gap: 1, py: 0.5 }}>
      <Box sx={{ mt: 0.25 }}>
        <ResultVerdictIcon verdict={result.verdict} />
      </Box>
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Box
          sx={{
            display: 'flex',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: 1,
          }}
        >
          <Typography variant="body2">{result.metric_name}</Typography>
          <Chip
            label={SOURCE_LABEL[result.source] ?? result.source}
            size="small"
            variant="outlined"
            sx={{ height: theme => theme.spacing(2.5) }}
          />
          <NeutralVerdictText verdict={result.verdict} />
          {result.override?.carried_from && (
            <CarriedReviewIndicator
              override={result.override}
              verdict={result.is_successful ?? null}
            />
          )}
          {details.length > 0 && (
            <Typography
              variant="caption"
              color="text.secondary"
              sx={theme => ({ fontFamily: theme.typography.fontFamilyCode })}
            >
              {details.join(' · ')}
            </Typography>
          )}
        </Box>
        {result.reason && (
          <Typography
            variant="caption"
            component="p"
            color="text.secondary"
            sx={{ mt: 0.25, wordBreak: 'break-word' }}
          >
            {result.reason}
          </Typography>
        )}
        {hint && (
          <Typography
            variant="caption"
            component="p"
            color="text.secondary"
            sx={{ mt: 0.25, fontStyle: 'italic' }}
          >
            {`Target: ${hint}`}
          </Typography>
        )}
      </Box>
    </Box>
  );
}

function Overline({ children }: { children: React.ReactNode }) {
  return (
    <Typography
      variant="caption"
      component="h4"
      color="text.secondary"
      sx={theme => ({
        display: 'block',
        mt: 0.5,
        fontWeight: 600,
        textTransform: 'uppercase',
        letterSpacing: theme.typography.overline.letterSpacing,
      })}
    >
      {children}
    </Typography>
  );
}

function ResultList({
  results,
  targetHints,
}: {
  results: StoredMetricResult[];
  targetHints?: Record<string, string>;
}) {
  // Not applicable results are listed after the rest, under their own heading.
  const applicable = results.filter(
    r => r.verdict !== RESULT_VERDICT.NOT_APPLICABLE
  );
  const notApplicable = results.filter(
    r => r.verdict === RESULT_VERDICT.NOT_APPLICABLE
  );
  const list = (rows: StoredMetricResult[]) => (
    <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0 }}>
      {rows.map(result => (
        <ResultRow key={result.id} result={result} targetHints={targetHints} />
      ))}
    </Box>
  );
  return (
    <>
      {applicable.length > 0 && list(applicable)}
      {notApplicable.length > 0 && (
        <>
          <Overline>Not applicable</Overline>
          {list(notApplicable)}
        </>
      )}
    </>
  );
}

function spanLabel(group: SpanResultGroup): string {
  return (
    group.results.find(r => r.span_name)?.span_name ?? group.span.span_name
  );
}

interface SpanMetricResultsProps {
  span: SpanNode;
  /** Target `on` to its description, shown on a not applicable result. */
  targetHints?: Record<string, string>;
  /** Selects a span under this one, from its heading. */
  onSelectSpan?: (span: SpanNode) => void;
}

/**
 * The units that judged the selected span and the spans under it, grouped by span, with
 * verdict, score, reason and a rule's measured value. Not applicable results are listed
 * apart, since they are not failures.
 */
export default function SpanMetricResults({
  span,
  targetHints,
  onSelectSpan,
}: SpanMetricResultsProps) {
  const groups = spanResultGroups(span);
  if (groups.length === 0) return null;
  const own = groups[0].span === span ? groups[0] : undefined;
  const below = own ? groups.slice(1) : groups;
  const tally = passedOfDecided(groups.flatMap(g => g.results));
  return (
    <Box
      component="section"
      aria-label="Judged spans"
      sx={{ borderTop: 1, borderColor: 'divider', pt: 0.5 }}
    >
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          gap: 1,
          minHeight: theme => theme.spacing(3.5),
        }}
      >
        <Typography
          variant="body2"
          component="h3"
          sx={{ fontWeight: 600, color: 'text.primary' }}
        >
          {own ? 'Judged on this span' : 'Judged under this span'}
        </Typography>
        <Typography variant="caption" color="text.secondary">
          {tally}
        </Typography>
      </Box>
      <Box sx={{ pl: 2.5, pb: 0.5 }}>
        {own && <ResultList results={own.results} targetHints={targetHints} />}
        {below.map(group => (
          <Box key={group.span.span_id} sx={{ mt: 1 }}>
            <Typography
              variant="caption"
              component="h4"
              sx={theme => ({
                display: 'block',
                fontFamily: theme.typography.fontFamilyCode,
              })}
            >
              {onSelectSpan ? (
                <Link
                  component="button"
                  type="button"
                  variant="caption"
                  underline="hover"
                  onClick={() => onSelectSpan(group.span)}
                  aria-label={`Select span ${spanLabel(group)}`}
                  sx={{ fontFamily: 'inherit' }}
                >
                  {spanLabel(group)}
                </Link>
              ) : (
                spanLabel(group)
              )}
            </Typography>
            <ResultList results={group.results} targetHints={targetHints} />
          </Box>
        ))}
      </Box>
    </Box>
  );
}
