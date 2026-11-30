'use client';

import React from 'react';
import { Box, Chip, Typography } from '@mui/material';
import ResultVerdictIcon from '@/components/common/ResultVerdictIcon';
import {
  RESULT_LEVEL,
  RESULT_SOURCE,
  RESULT_VERDICT,
  type ResultSource,
} from '@/constants/metric-results';
import type { StoredMetricResult } from '@/utils/api-client/interfaces/metric-results';
import { measuredText, scoreValueText } from '@/utils/result-checks';

const SOURCE_LABEL: Record<ResultSource, string> = {
  [RESULT_SOURCE.TEST]: 'Test run',
  [RESULT_SOURCE.TRACE]: 'Production',
};

/**
 * The results that judged this span on its own: the units per-span and per-turn metrics
 * picked out here. A metric's combined result is shown with the turn and conversation
 * metrics above, so it isn't repeated.
 */
export function spanUnitResults(
  results: StoredMetricResult[] | undefined
): StoredMetricResult[] {
  return (results ?? []).filter(r => r.level === RESULT_LEVEL.UNIT);
}

function ResultRow({ result }: { result: StoredMetricResult }) {
  const score = scoreValueText(result.score ?? result.score_label);
  const measured = measuredText(result.measured, result.expected);
  const details = [score && `Score ${score}`, measured].filter(Boolean);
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
      </Box>
    </Box>
  );
}

function ResultList({
  heading,
  results,
}: {
  heading?: string;
  results: StoredMetricResult[];
}) {
  return (
    <>
      {heading && (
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
          {heading}
        </Typography>
      )}
      <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0 }}>
        {results.map(result => (
          <ResultRow key={result.id} result={result} />
        ))}
      </Box>
    </>
  );
}

/**
 * The metrics that judged the selected span, with verdict, score, reason and a rule's
 * measured value. Not applicable results are listed apart, since they are not failures.
 */
export default function SpanMetricResults({
  results,
}: {
  results: StoredMetricResult[];
}) {
  if (results.length === 0) return null;
  const applicable = results.filter(
    r => r.verdict !== RESULT_VERDICT.NOT_APPLICABLE
  );
  const notApplicable = results.filter(
    r => r.verdict === RESULT_VERDICT.NOT_APPLICABLE
  );
  const failed = applicable.filter(r => r.verdict === RESULT_VERDICT.FAIL);
  const passed = applicable.filter(r => r.verdict === RESULT_VERDICT.PASS);
  const decided = passed.length + failed.length;
  return (
    <Box
      component="section"
      aria-label="Judged on this span"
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
          Judged on this span
        </Typography>
        {decided > 0 && (
          <Typography variant="caption" color="text.secondary">
            {`${passed.length} of ${decided} passed`}
          </Typography>
        )}
      </Box>
      <Box sx={{ pl: 2.5, pb: 0.5 }}>
        {applicable.length > 0 && <ResultList results={applicable} />}
        {notApplicable.length > 0 && (
          <ResultList heading="Not applicable" results={notApplicable} />
        )}
      </Box>
    </Box>
  );
}
