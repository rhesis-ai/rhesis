/**
 * Server-side, cross-request cache for the small lookups every server render
 * repeats: `/auth/providers`, `/auth/terms-status`, `/features`,
 * `/me/permissions`, `/projects/mine` and `/users/settings`. React `cache()`
 * only dedupes inside one render, so each page load asked the backend for all
 * of them again, alongside the page's own data call.
 *
 * Same shape as `organization-cache.ts`: a pending load is shared, failures are
 * not kept, and entries expire after their TTL.
 *
 * Instances do not share the map, so clearing an entry on a write would only
 * reach the instance that forwarded it. Instead the BFF stamps the writer's
 * browser with {@link LOOKUP_VERSION_COOKIE}, and the per-user keys include it:
 * the writer's next render misses whichever instance serves it. Everyone else
 * sees the change within the TTL.
 */
import type { NextResponse } from 'next/server';
import { shouldUseSecureCookies } from './url-resolver';

const MAX_ENTRIES = 2000;

/** Set by the BFF on a successful write that changes a cached lookup. */
export const LOOKUP_VERSION_COOKIE = 'rh_lookups_v';

interface Entry {
  // A pending load too, so concurrent renders share one backend call.
  value: Promise<unknown>;
  expiresAt: number;
}

// On globalThis so every server bundle shares one map.
const globalStore = globalThis as typeof globalThis & {
  __rhesisServerRequestCache?: Map<string, Entry>;
};
const entries = (globalStore.__rhesisServerRequestCache ??= new Map());

/**
 * Return the cached answer for `key`, or load it and keep it for `ttlMs`.
 *
 * `keep` decides whether a loaded answer may be cached at all; one it rejects
 * is returned but asked for again next time.
 */
export async function cachedAcrossRequests<T>(
  key: string,
  ttlMs: number,
  load: () => Promise<T>,
  keep: (value: T) => boolean = () => true
): Promise<T> {
  const hit = entries.get(key);
  if (hit && hit.expiresAt > Date.now()) return hit.value as Promise<T>;

  const value = load();
  const entry: Entry = { value, expiresAt: Date.now() + ttlMs };
  entries.delete(key);
  entries.set(key, entry);
  if (entries.size > MAX_ENTRIES) {
    // Maps iterate in insertion order, so the first key is the oldest write.
    entries.delete(entries.keys().next().value as string);
  }
  try {
    const resolved = await value;
    if (!keep(resolved) && entries.get(key) === entry) entries.delete(key);
    return resolved;
  } catch (error) {
    // Don't keep a failure; the next render tries again.
    if (entries.get(key) === entry) entries.delete(key);
    throw error;
  }
}

const WRITE_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);
// Projects and memberships change the project list and permissions; user
// writes change settings and roles; organisation writes include onboarding,
// which creates the first projects; models and the platform key change the
// model readiness `/features` reports.
const LOOKUP_WRITE_PATH =
  /^\/(projects|users|organizations|models|platform)(\/|$)/;

/** Whether a backend write can change a cached per-user lookup. */
export function writeChangesLookups(
  method: string,
  backendPath: string
): boolean {
  return (
    WRITE_METHODS.has(method.toUpperCase()) &&
    LOOKUP_WRITE_PATH.test(backendPath)
  );
}

/** Move this browser onto fresh lookup keys, on every instance. */
export function stampLookupVersion(response: NextResponse): void {
  response.cookies.set(LOOKUP_VERSION_COOKIE, String(Date.now()), {
    httpOnly: true,
    sameSite: 'lax',
    path: '/',
    secure: shouldUseSecureCookies(),
  });
}

// Browser-supplied key parts are bounded, so a client cycling through cookie
// values cannot flood the map and evict everyone else's entries.
const LOOKUP_VERSION = /^\d{1,16}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The lookup version cookie's value, or '' when it is not one we wrote. */
export function parseLookupVersion(raw: string | undefined): string {
  return raw && LOOKUP_VERSION.test(raw) ? raw : '';
}

/** Whether an active-project id may be part of a cache key. */
export function isCacheableProjectId(projectId: string | undefined): boolean {
  return projectId === undefined || UUID.test(projectId);
}

/** The key prefix for one user's lookups, including their lookup version. */
export function userKey(identity: {
  organizationId: string;
  userId: string;
  lookupVersion: string;
}): string {
  return `${identity.organizationId}:${identity.userId}:${identity.lookupVersion}`;
}

/** Drop every entry. For tests. */
export function clearServerRequestCache(): void {
  entries.clear();
}
