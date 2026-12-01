'use client';

import Box from '@mui/material/Box';
import Grid from '@mui/material/Grid';
import Typography from '@mui/material/Typography';
import { useSearchParams } from 'next/navigation';
import DetailTabNav from '@/components/common/DetailTabNav';
import DetailTabPanel from '@/components/common/DetailTabPanel';
import { SectionCard } from '@/components/common/SectionCard';
import {
  PageLayout,
  PageTitlePlaceholder,
} from '@/components/layout/PageLayout';
import SectionPlaceholder from '@/components/loading/SectionPlaceholder';
import { SkeletonMode } from '@/components/loading/SkeletonMode';
import {
  noop,
  PLACEHOLDER_TEXT,
  TextPlaceholder,
} from '@/components/loading/TextPlaceholder';
import { BATCH_TAB, BATCH_TAB_PARAM } from '@/constants/test-run-batches';
import KpiCard from '@/app/(protected)/test-runs/[identifier]/components/summary/KpiCard';
import { BATCH_CRUMBS, BATCH_TABS, batchTabIndex } from './components/tabs';

const KPI_TITLES = ['Pass rate', 'Passed', 'Runs done', 'Cost'];
const RUN_ROWS = ['row-1', 'row-2', 'row-3'];

/** The group page with its numbers pending. */
export default function TestRunBatchLoading() {
  const activeTab = batchTabIndex(useSearchParams().get(BATCH_TAB_PARAM));

  return (
    <SkeletonMode>
      <PageLayout
        breadcrumbs={BATCH_CRUMBS}
        pendingCrumbs={1}
        title={<PageTitlePlaceholder />}
        metadata={
          <Typography variant="body2">
            <TextPlaceholder>{PLACEHOLDER_TEXT.long}</TextPlaceholder>
          </Typography>
        }
      >
        <DetailTabNav
          tabs={[...BATCH_TABS]}
          activeIndex={activeTab}
          onChange={noop}
          aria-label="Test run group sections"
        />
        <DetailTabPanel value={activeTab} index={activeTab} prefix="batch">
          {BATCH_TABS[activeTab].key === BATCH_TAB.SUMMARY ? (
            <>
              <Box sx={{ mb: 4 }}>
                <Grid container spacing={3}>
                  {KPI_TITLES.map(title => (
                    <Grid key={title} size={{ xs: 12, sm: 6, md: 3 }}>
                      <KpiCard title={title} value={PLACEHOLDER_TEXT.count} />
                    </Grid>
                  ))}
                </Grid>
              </Box>
              <SectionCard title="Runs in this group">
                {RUN_ROWS.map(key => (
                  <Typography key={key} variant="body2" sx={{ py: 1 }}>
                    <TextPlaceholder>{PLACEHOLDER_TEXT.long}</TextPlaceholder>
                  </Typography>
                ))}
              </SectionCard>
            </>
          ) : (
            <SectionPlaceholder />
          )}
        </DetailTabPanel>
      </PageLayout>
    </SkeletonMode>
  );
}
