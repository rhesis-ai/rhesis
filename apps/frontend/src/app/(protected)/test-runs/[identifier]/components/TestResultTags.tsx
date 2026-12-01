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
  // After a saved change the parent gets the fresh result, so its table
  // shows the new tags.
  const refreshParent = async () => {
    try {
      const updated = await new ApiClientFactory()
        .getTestResultsClient()
        .getTestResult(testResult.id);
      onUpdate(updated);
    } catch (_error) {}
  };

  return (
    <EntityTagsCard
      entityType={EntityType.TEST_RESULT}
      entity={testResult}
      onSaved={refreshParent}
    />
  );
}
