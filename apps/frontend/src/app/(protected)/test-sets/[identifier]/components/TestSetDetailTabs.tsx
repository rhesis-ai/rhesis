'use client';

import React, { useCallback } from 'react';
import { Box } from '@mui/material';
import DetailTabNav from '@/components/common/DetailTabNav';
import DetailTabPanel from '@/components/common/DetailTabPanel';
import { useDetailTabNav } from '@/hooks/useDetailTabNav';
import { useRouter } from 'next/navigation';
import { TestSet } from '@/utils/api-client/interfaces/test-set';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';
import { TasksAndCommentsWrapper } from '@/components/tasks/TasksAndCommentsWrapper';
import TestSetDetailsCard from './TestSetDetailsCard';
import TestSetMetrics from './TestSetMetrics';
import EntityTagsCard from '@/components/common/EntityTagsCard';
import { EntityType } from '@/utils/api-client/interfaces/tag';
import { can, useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import TestSetLinkedTestsSection from './TestSetLinkedTestsSection';
import TestSetRunsGrid from './TestSetRunsGrid';
import { TAB_ICONS, TAB_KEYS, TAB_LABELS } from './tabs';

interface TestSetDetailTabsProps {
  testSet: TestSet;
  testCount: number;
  /** Server-prefetched first page of the Tests tab; undefined falls back to a client fetch. */
  initialTests?: TestDetail[];
  isGenerating?: boolean;
  currentUserId: string;
  currentUserName: string;
  currentUserPicture?: string;
}

export default function TestSetDetailTabs({
  testSet,
  testCount,
  initialTests,
  isGenerating = false,
  currentUserId,
  currentUserName,
  currentUserPicture,
}: TestSetDetailTabsProps) {
  const router = useRouter();
  const { activeTab, handleTabChange } = useDetailTabNav(TAB_KEYS);
  const canTag = useCan(Capability.TestSet.UPDATE);
  const canEditTestSet = can(testSet, Capability.TestSet.UPDATE);

  const navTabs = TAB_KEYS.map((key, index) => {
    const Icon = TAB_ICONS[key];
    return {
      key,
      label: TAB_LABELS[key],
      ...(Icon && { icon: <Icon /> }),
      id: `test-set-detail-tab-${index}`,
      'aria-controls': `test-set-detail-tabpanel-${index}`,
    };
  });

  const handleUpdate = useCallback(() => {
    router.refresh();
  }, [router]);

  return (
    <Box>
      <DetailTabNav
        tabs={navTabs}
        activeIndex={activeTab}
        onChange={handleTabChange}
        aria-label="Test set detail tabs"
      />

      <DetailTabPanel value={activeTab} index={0} prefix="test-set-detail">
        <TestSetDetailsCard testSet={testSet} onUpdate={handleUpdate} />
        <TestSetMetrics
          testSetId={testSet.id as string}
          editable={canEditTestSet}
          inFile={Boolean(testSet.kept_in_file)}
        />
        <EntityTagsCard
          entityType={EntityType.TEST_SET}
          entity={testSet}
          disabled={!canTag}
        />
      </DetailTabPanel>

      <DetailTabPanel value={activeTab} index={1} prefix="test-set-detail">
        <TestSetLinkedTestsSection
          testSetId={testSet.id as string}
          testSetType={testSet.test_set_type?.type_value}
          testCount={testCount}
          initialTests={initialTests}
          isGenerating={isGenerating}
          editable={canEditTestSet}
        />
      </DetailTabPanel>

      <DetailTabPanel value={activeTab} index={2} prefix="test-set-detail">
        <TestSetRunsGrid testSetId={testSet.id as string} />
      </DetailTabPanel>

      <DetailTabPanel value={activeTab} index={3} prefix="test-set-detail">
        <TasksAndCommentsWrapper
          entityType="TestSet"
          entityId={testSet.id as string}
          currentUserId={currentUserId}
          currentUserName={currentUserName}
          currentUserPicture={currentUserPicture}
        />
      </DetailTabPanel>
    </Box>
  );
}
