'use client';

import { Box } from '@mui/material';
import { DetailTabNav } from '@/components/common/DetailTabNav';
import { SkeletonMode } from '@/components/loading/SkeletonMode';
import { noop } from '@/components/loading/TextPlaceholder';
import type { RunComparison } from '@/utils/api-client/interfaces/test-run';
import ComparisonExplanation from './ComparisonExplanation';
import ComparisonVerdict from './ComparisonVerdict';
import { COMPARISON_TABS } from './comparison-tabs';

const line = (what: string) => ({
  what,
  failing: '00 of 00',
  passing: '00 of 00',
  example: 'placeholder',
});
const EXPLANATION = {
  differences: [
    line('Placeholder for a fact'),
    line('Placeholder for a longer fact'),
  ],
  model: {
    summary: 'Placeholder for a sentence on what the agent did instead',
  },
};
/** Only its lengths show. */
const COMPARISON: RunComparison = {
  verdict: 'worse',
  metrics: [
    {
      name: 'Placeholder metric',
      tests: 0,
      before: 0,
      after: 0,
      delta: 0,
      noise: 0,
      p: 0,
      verdict: 'worse',
    },
  ],
  explanation: EXPLANATION,
};

/** The comparison below its title, its values greyed out while they load. */
export default function ComparisonPlaceholder() {
  return (
    <SkeletonMode>
      <Box inert sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
        <ComparisonVerdict comparison={COMPARISON} />
        <DetailTabNav
          tabs={COMPARISON_TABS}
          activeIndex={0}
          onChange={noop}
          pendingLabels
          aria-label="Comparison"
        />
        <ComparisonExplanation explanation={EXPLANATION} onShowExample={noop} />
      </Box>
    </SkeletonMode>
  );
}
