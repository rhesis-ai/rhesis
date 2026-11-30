'use client';

import * as React from 'react';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import EntityTagsCard from '@/components/common/EntityTagsCard';
import { TestDetail } from '@/utils/api-client/interfaces/tests';
import { EntityType } from '@/utils/api-client/interfaces/tag';

interface TestFormElementsCardProps {
  test: TestDetail;
  onUpdate?: () => void;
}

/** The test's tags, added and removed in place. */
export default function TestFormElementsCard({
  test,
}: TestFormElementsCardProps) {
  const canEditTest = useCan(Capability.Test.UPDATE);
  return (
    <EntityTagsCard
      entityType={EntityType.TEST}
      entity={test}
      disabled={!canEditTest}
    />
  );
}
