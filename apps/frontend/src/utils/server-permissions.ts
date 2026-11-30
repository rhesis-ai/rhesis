import { cache } from 'react';
import {
  createServerApiFactory,
  getServerIdentity,
} from '@/utils/api-client/server-factory';
import {
  cachedAcrossRequests,
  isCacheableProjectId,
  userKey,
} from '@/utils/server-request-cache';
import { getServerActiveProjectId } from '@/utils/server-active-project';
import { FeatureName } from '@/constants/features';
import type { FeaturesResponse } from '@/utils/api-client/features-client';
import { can } from '@/utils/affordances';

/**
 * Cached server-side fetchers for features and permissions.
 * `React.cache()` deduplicates within a single RSC render pass, so
 * `layout.tsx` and `page.tsx` (via `prefetchList` / `hasServerCapability`)
 * share one `GET /features` and one `GET /me/permissions` call instead of
 * two each, and `cachedAcrossRequests` keeps them across renders.
 *
 * Both are per user: `/features` carries the user's model readiness. The
 * caller's own writes move them to fresh keys (see `server-request-cache.ts`);
 * changes someone else makes show within the TTL, which stays under the
 * backend's own 45 s permission cache. The backend still enforces every call,
 * so a stale "yes" only lets a fetch through that then answers 403.
 */
const LOOKUP_TTL_MS = 30_000;

export const getServerFeatures = cache(async (): Promise<FeaturesResponse> => {
  const [factory, identity] = await Promise.all([
    createServerApiFactory(),
    getServerIdentity(),
  ]);
  const load = () => factory.getFeaturesClient().getFeatures();
  if (!identity) return load();
  return cachedAcrossRequests(
    `features:${userKey(identity)}`,
    LOOKUP_TTL_MS,
    load
  );
});

export const getServerPermissions = cache(async (): Promise<string[]> => {
  const [factory, identity, projectId] = await Promise.all([
    createServerApiFactory(),
    getServerIdentity(),
    getServerActiveProjectId(),
  ]);
  const load = () => factory.getPermissionsClient().getMyPermissions(projectId);
  if (!identity || !isCacheableProjectId(projectId)) return load();
  return cachedAcrossRequests(
    `permissions:${userKey(identity)}:${projectId ?? ''}`,
    LOOKUP_TTL_MS,
    load
  );
});

/**
 * Server-side counterpart of `useCan`/`useCanWithStatus` for gating a page's
 * initial server-rendered fetch, not just its client-side render.
 *
 * When the RBAC feature is off, every ambient check is a permissive no-op
 * (matches `useCan`'s behavior); when it's on, checks membership in
 * `GET /me/permissions` for the active project via the same `can()`
 * primitive `useCan`/`useCanWithStatus` use client-side, so server and client
 * can't independently drift on what "has this capability" means. Fails
 * closed (returns `false`) on any error, since the caller uses this to
 * decide whether it's safe to fetch and expose data.
 */
export async function hasServerCapability(
  capability: string
): Promise<boolean> {
  try {
    // Asked for together: waiting on /features first adds a round trip to
    // every page. The permissions answer is unused when RBAC is off.
    const [features, permissions] = await Promise.all([
      getServerFeatures(),
      getServerPermissions().catch(() => null),
    ]);

    if (!features.enabled.includes(FeatureName.RBAC)) {
      return true;
    }

    return (
      permissions !== null &&
      can({ permitted_actions: permissions }, capability)
    );
  } catch {
    return false;
  }
}
