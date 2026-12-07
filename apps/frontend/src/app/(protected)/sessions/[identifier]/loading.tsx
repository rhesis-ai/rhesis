'use client';

import DetailMetadataStrip from '@/components/common/DetailMetadataStrip';
import DetailTabNav from '@/components/common/DetailTabNav';
import { DetailTabPanel } from '@/components/common/DetailTabPanel';
import {
  PageLayout,
  PageTitlePlaceholder,
} from '@/components/layout/PageLayout';
import SectionPlaceholder from '@/components/loading/SectionPlaceholder';
import { SkeletonMode } from '@/components/loading/SkeletonMode';
import { noop, PLACEHOLDER_TEXT } from '@/components/loading/TextPlaceholder';
import { SESSION_TABS } from '@/constants/dev-sessions';
import { directoryCrumb, PAGE_HEADERS } from '@/constants/page-headers';

/** The session page with its Plan tab, the values pending. */
export default function SessionDetailLoading() {
  return (
    <SkeletonMode>
      <PageLayout
        breadcrumbs={[directoryCrumb(PAGE_HEADERS.sessions)]}
        pendingCrumbs={1}
        title={<PageTitlePlaceholder />}
        metadata={
          <DetailMetadataStrip
            items={[
              { label: 'Status', value: PLACEHOLDER_TEXT.crumb },
              { label: 'Repository', value: PLACEHOLDER_TEXT.crumb },
              { label: 'Started', value: PLACEHOLDER_TEXT.date },
            ]}
          />
        }
      >
        <DetailTabNav
          tabs={SESSION_TABS.map(({ key, label }) => ({ key, label }))}
          activeIndex={0}
          onChange={noop}
          aria-label="Session sections"
          scrollable
        />
        <DetailTabPanel value={0} index={0} prefix="session">
          <SectionPlaceholder title="What the coding agent read" />
          <SectionPlaceholder title="The plan" />
        </DetailTabPanel>
      </PageLayout>
    </SkeletonMode>
  );
}
