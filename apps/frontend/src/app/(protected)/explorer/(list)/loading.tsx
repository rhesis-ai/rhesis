'use client';

import { SkeletonMode } from '@/components/loading/SkeletonMode';
import ExplorerClient from '@/app/(protected)/explorer/ExplorerClient';

/** The Explorer page itself, drawn as placeholders until its data arrives. */
export default function ExplorerLoading() {
  return (
    <SkeletonMode>
      <ExplorerClient />
    </SkeletonMode>
  );
}
