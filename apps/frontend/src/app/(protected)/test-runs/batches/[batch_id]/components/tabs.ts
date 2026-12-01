// Kept apart from BatchPageClient so the route's loading view can draw the
// same tabs and trail without pulling the page in.

import { directoryCrumb, PAGE_HEADERS } from '@/constants/page-headers';
import { BATCH_TAB, type BatchTab } from '@/constants/test-run-batches';

export const BATCH_TABS: readonly { key: BatchTab; label: string }[] = [
  { key: BATCH_TAB.SUMMARY, label: 'Summary' },
  { key: BATCH_TAB.RUNS, label: 'Runs' },
  { key: BATCH_TAB.CONFIGURATION, label: 'Configuration' },
];

export function batchTabIndex(key: string | null): number {
  const index = BATCH_TABS.findIndex(tab => tab.key === key);
  return index >= 0 ? index : 0;
}

/** The trail before the group's own title. */
export const BATCH_CRUMBS = [directoryCrumb(PAGE_HEADERS.testRuns)];

export const DEFAULT_BATCH_TITLE = 'Test run group';
