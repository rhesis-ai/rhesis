'use client';

import React from 'react';
import EntityTagsCard from '@/components/common/EntityTagsCard';
import { EntityType } from '@/utils/api-client/interfaces/tag';
import { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { ApiClientFactory } from '@/utils/api-client/client-factory';

interface TestResultTagsProps {
  testResult: TestResultDetail;
  onUpdate: (updatedTest: TestResultDetail) => void;
}

/** The test result's tags in their own card, saved as they change. */
export default function TestResultTags({
  testResult,
  onUpdate,
}: TestResultTagsProps) {
  // BaseTag saves each change itself; afterwards the parent gets the fresh
  // result so its table shows the new tags. The delay lets those calls finish.
  const refreshParent = () => {
    setTimeout(async () => {
      try {
        const updated = await new ApiClientFactory()
          .getTestResultsClient()
          .getTestResult(testResult.id);
        onUpdate(updated);
      } catch (_error) {}
    }, 500);
  };

  return (
    <EntityTagsCard
      entityType={EntityType.TEST_RESULT}
      entity={testResult}
      onChange={refreshParent}
    />
  );
}
