'use client';

import { useQueryClient } from '@tanstack/react-query';
import { useParams } from 'next/navigation';
import { Typography } from '@mui/material';
import {
  PageLayout,
  PageTitlePlaceholder,
} from '@/components/layout/PageLayout';
import { SkeletonMode } from '@/components/loading/SkeletonMode';
import { TextPlaceholder } from '@/components/loading/TextPlaceholder';
import { directoryCrumb, PAGE_HEADERS } from '@/constants/page-headers';
import { testRunNameKeys } from '@/constants/query-keys';
import ComparisonPlaceholder from '../components/ComparisonPlaceholder';
import ComparisonTitle, {
  comparisonCrumbs,
} from '../components/ComparisonTitle';

/** The comparison while both runs load, under the run's name when it was on screen before. */
export default function ComparisonLoading() {
  const { identifier } = useParams<{ identifier: string }>();
  const name = useQueryClient().getQueryData<string>(
    testRunNameKeys.detail(identifier)
  );

  return (
    <SkeletonMode>
      <PageLayout
        breadcrumbs={
          name
            ? comparisonCrumbs({ id: identifier, name })
            : [directoryCrumb(PAGE_HEADERS.testRuns)]
        }
        pendingCrumbs={name ? 0 : 2}
        title={
          name ? (
            <ComparisonTitle name={name}>
              <Typography variant="h4" component="span">
                <TextPlaceholder />
              </Typography>
            </ComparisonTitle>
          ) : (
            <PageTitlePlaceholder />
          )
        }
      >
        <ComparisonPlaceholder />
      </PageLayout>
    </SkeletonMode>
  );
}
