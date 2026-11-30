'use client';

import React from 'react';
import EntityTagsCard from '@/components/common/EntityTagsCard';
import { EntityType } from '@/utils/api-client/interfaces/tag';
import { TestRunDetail } from '@/utils/api-client/interfaces/test-run';

interface TestRunTagsProps {
  testRun: TestRunDetail;
}

export default function TestRunTags({ testRun }: TestRunTagsProps) {
  return <EntityTagsCard entityType={EntityType.TEST_RUN} entity={testRun} />;
}
