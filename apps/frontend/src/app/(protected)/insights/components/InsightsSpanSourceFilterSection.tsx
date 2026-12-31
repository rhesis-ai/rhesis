'use client';

import * as React from 'react';
import { Box, Typography } from '@mui/material';
import { FilterSection, filterChipSx } from '@/components/common/FilterDrawer';
import {
  SPAN_SOURCE,
  SPAN_SOURCE_OPTIONS,
  type SpanSource,
} from '../utils/span-insights';

interface InsightsSpanSourceFilterSectionProps {
  source: SpanSource;
  onSourceChange: (source: SpanSource) => void;
}

/**
 * Which results the by-span view counts. A test run's carry an endpoint and a run,
 * production's carry neither, so the endpoint and picked runs only narrow test runs on their own.
 */
export default function InsightsSpanSourceFilterSection({
  source,
  onSourceChange,
}: InsightsSpanSourceFilterSectionProps) {
  return (
    <FilterSection title="Results from">
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
        {SPAN_SOURCE_OPTIONS.map(option => (
          <Box
            key={option.value}
            component="button"
            type="button"
            onClick={() => onSourceChange(option.value)}
            sx={filterChipSx(source === option.value)}
          >
            {option.label}
          </Box>
        ))}
      </Box>
      {source !== SPAN_SOURCE.TESTS && (
        <Typography
          variant="caption"
          color="text.secondary"
          sx={{ display: 'block', mt: 1 }}
        >
          Production results belong to no endpoint or test run, so while they
          are counted the endpoint and picked runs narrow nothing.
        </Typography>
      )}
    </FilterSection>
  );
}
