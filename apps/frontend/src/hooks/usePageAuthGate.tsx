'use client';

import React from 'react';
import Box from '@mui/material/Box';
import Typography from '@mui/material/Typography';
import { useSession } from 'next-auth/react';
import {
  PageLayout,
  PageTitlePlaceholder,
  type BreadcrumbItem,
} from '@/components/layout/PageLayout';
import { useCanWithStatus } from '@/components/common/Can';
import AccessDenied from '@/components/common/AccessDenied';
import { isAuthenticated, isSessionLoading } from '@/hooks/useIsAuthenticated';
import {
  SkeletonMode,
  useSkeletonMode,
} from '@/components/loading/SkeletonMode';

export interface UsePageAuthGateOptions {
  /** A single capability, or two combined with OR (e.g. Annotations' TestResult.READ / Telemetry.READ). */
  capability: string | readonly [string, string];
  /** Noun used in the `AccessDenied` message, e.g. `endpoints`. */
  resource: string;
  /** Left out by a detail page, whose title is the record's own name. */
  title?: string;
  description?: string;
  breadcrumbs?: BreadcrumbItem[];
  /** A detail page: the title waits for the record, so draw a placeholder. */
  pendingTitle?: boolean;
}

interface GateFlags {
  /** The resolved answer, for effects that must not fire before it lands. */
  allowed: boolean;
  loading: boolean;
}

type PageAuthGateResult =
  | ({ ready: true } & GateFlags)
  | ({ ready: false; node: React.ReactNode } & GateFlags);

/**
 * The read guard every protected page applies: session loading -> no session
 * -> permissions loading -> AccessDenied, in that order, identical across
 * every page. This is the CLIENT-side check -- it always re-verifies,
 * independent of whatever `fetchListPage` decided server-side about whether to
 * embed data (see that function's docstring for why both layers matter).
 *
 * While it waits it draws the page's own header and nothing else. The header
 * is text the page already knows, so it costs nothing to show at once, and the
 * page that replaces it starts at the same place. A spinner in its stead reads
 * as a different page arriving rather than this one loading, and a body
 * skeleton here would be a guess at a shape only the page itself knows -- a
 * route's `loading.tsx` draws that, from the page.
 *
 * Capped at two capabilities (OR'd) because `useCanWithStatus` is a hook and
 * can't be called a variable number of times per render -- today only
 * Annotations needs two; extend this if a third page ever needs more.
 */
export function usePageAuthGate({
  capability,
  resource,
  title,
  description,
  breadcrumbs,
  pendingTitle,
}: UsePageAuthGateOptions): PageAuthGateResult {
  const { status } = useSession();
  const [primary, secondary] = Array.isArray(capability)
    ? capability
    : [capability, undefined];

  const a = useCanWithStatus(primary);
  const b = useCanWithStatus(secondary ?? primary);

  const allowed = secondary ? a.allowed || b.allowed : a.allowed;
  const loading = secondary ? a.loading || b.loading : a.loading;
  const skeleton = useSkeletonMode();
  const flags: GateFlags = { allowed, loading };

  // A loading view draws the page itself; the real page applies this gate.
  if (skeleton) return { ready: true, ...flags };

  const crumbs = breadcrumbs ?? [];

  // Skeleton mode so the layout marks itself `aria-busy` and announces the
  // wait, rather than leaving an empty body silent to a screen reader. A
  // detail page's title is the record's name, which hasn't arrived either.
  const waiting = (
    <SkeletonMode>
      <PageLayout
        title={pendingTitle ? <PageTitlePlaceholder /> : title}
        description={pendingTitle ? undefined : description}
        breadcrumbs={crumbs}
        pendingCrumbs={pendingTitle ? 1 : 0}
      >
        {null}
      </PageLayout>
    </SkeletonMode>
  );

  if (isSessionLoading(status))
    return { ready: false, node: waiting, ...flags };

  // Before the permission checks, because without a session the permission
  // query never runs: `loading` would stay true for good and nothing below
  // would ever be reached.
  if (!isAuthenticated(status)) {
    return {
      ready: false,
      node: (
        <PageLayout
          title={title}
          description={description}
          breadcrumbs={crumbs}
        >
          <Box sx={{ p: 3 }}>
            <Typography color="error">
              Session expired. Please refresh the page or log in again.
            </Typography>
          </Box>
        </PageLayout>
      ),
      ...flags,
    };
  }

  if (loading) return { ready: false, node: waiting, ...flags };

  if (!allowed) {
    return {
      ready: false,
      node: <AccessDenied resource={resource} />,
      ...flags,
    };
  }

  return { ready: true, ...flags };
}
