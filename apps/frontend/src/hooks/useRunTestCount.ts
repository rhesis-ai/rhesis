'use client';

import { useEffect, useState } from 'react';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { tagFilter } from '@/utils/odata-filter';
import type { TagMatch } from '@/components/common/run-drawer/run-drawer-types';

/**
 * How many tests a Run click will execute: the tests in each test set (only
 * those carrying any of `testsTagged`, when given), times the runs started
 * per test set (one per experiment version). The backend checks this total
 * against the quota, so the drawer can too.
 *
 * Each set is counted on its own, so `perSet` also says which sets would
 * contribute nothing. A batch leaves those out instead of refusing, and the
 * drawer says so before the run starts.
 *
 * `null` while loading, when disabled, or if a count fails -- the caller
 * treats that as unknown and lets the backend's 402 decide.
 */
export interface RunTestCount {
  /** Tests across every set, times the runs started per set. */
  total: number;
  /** Test set id -> how many of its tests match, before the per-set multiplier. */
  perSet: Record<string, number>;
}

export function useRunTestCount(
  testSetIds: string[],
  runsPerTestSet: number,
  enabled: boolean,
  testsTagged: string[] = [],
  testsTaggedMatch: TagMatch = 'any'
): RunTestCount | null {
  const key = JSON.stringify([testSetIds, testsTagged, testsTaggedMatch]);
  const [counted, setCounted] = useState<{
    key: string;
    perSet: Record<string, number>;
  } | null>(null);

  useEffect(() => {
    const [ids, tagged, match] = JSON.parse(key) as [
      string[],
      string[],
      TagMatch,
    ];
    if (!enabled || ids.length === 0) return;
    let cancelled = false;
    const client = new ApiClientFactory().getTestSetsClient();
    const filter = tagged.length > 0 ? tagFilter(tagged, match) : undefined;
    Promise.all(
      ids.map(id =>
        client.getTestSetTests(id, {
          limit: 1,
          ...(filter ? { $filter: filter } : {}),
        })
      )
    )
      .then(pages => {
        if (cancelled) return;
        const perSet = Object.fromEntries(
          pages.map((page, i) => [ids[i], page.pagination.totalCount])
        );
        setCounted({ key, perSet });
      })
      .catch(() => {
        if (!cancelled) setCounted(null);
      });
    return () => {
      cancelled = true;
    };
  }, [key, enabled]);

  if (!enabled || !counted || counted.key !== key) return null;
  const tests = Object.values(counted.perSet).reduce((sum, n) => sum + n, 0);
  return { total: tests * runsPerTestSet, perSet: counted.perSet };
}
