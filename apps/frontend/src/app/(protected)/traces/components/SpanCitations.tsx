'use client';

import React from 'react';
import { Box, Typography } from '@mui/material';
import ResultVerdictIcon from '@/components/common/ResultVerdictIcon';
import { RESULT_SOURCE, type ResultSource } from '@/constants/metric-results';
import type { SpanCitation } from '@/utils/api-client/interfaces/metric-results';

const SOURCE_LABEL: Record<ResultSource, string> = {
  [RESULT_SOURCE.TEST]: 'Test run',
  [RESULT_SOURCE.TRACE]: 'Production',
};

/** "Cited by these metrics": the judges whose score rests on the selected span. */
export default function SpanCitations({
  citations,
}: {
  citations?: SpanCitation[];
}) {
  const titleId = React.useId();
  if (!citations?.length) return null;
  return (
    <Box component="section" aria-labelledby={titleId}>
      <Typography
        id={titleId}
        variant="subtitle2"
        component="h3"
        sx={{ mb: 0.5 }}
      >
        Cited by
      </Typography>
      <Typography variant="caption" color="text.secondary" component="p">
        These judges read the trace and based their score on this span.
      </Typography>
      <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0, mt: 0.5 }}>
        {citations.map(citation => (
          <Box
            component="li"
            key={`${citation.metric_id ?? citation.metric_name}-${citation.source}`}
            sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.25 }}
          >
            <ResultVerdictIcon verdict={citation.verdict} />
            <Typography variant="body2">{citation.metric_name}</Typography>
            <Typography variant="caption" color="text.secondary">
              {SOURCE_LABEL[citation.source] ?? citation.source}
            </Typography>
          </Box>
        ))}
      </Box>
    </Box>
  );
}
