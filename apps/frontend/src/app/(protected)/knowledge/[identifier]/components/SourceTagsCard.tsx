'use client';

import * as React from 'react';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import EntityTagsCard from '@/components/common/EntityTagsCard';
import { Source } from '@/utils/api-client/interfaces/source';
import { EntityType } from '@/utils/api-client/interfaces/tag';
import type { UUID } from 'crypto';

interface SourceTagsCardProps {
  source: Source;
  userId?: UUID;
  onUpdate?: () => void;
}

/** The source's tags, added and removed in place. */
export default function SourceTagsCard({ source }: SourceTagsCardProps) {
  const canEditSource = useCan(Capability.Source.UPDATE);
  return (
    <EntityTagsCard
      entityType={EntityType.SOURCE}
      entity={source}
      disabled={!canEditSource}
    />
  );
}
