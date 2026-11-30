import { cache } from 'react';
import { cookies, headers } from 'next/headers';
import { ApiClientFactory } from './client-factory';
import { getServerActiveProjectId } from '../server-active-project';
import {
  LOOKUP_VERSION_COOKIE,
  parseLookupVersion,
} from '../server-request-cache';
import { decodeJwtUser, getFreshAccessToken } from '@/auth';
import { webClientHeaders } from '../provenance';
import { provideServerRequestHeaders } from './request-headers';

// One holder per RSC render: set from the incoming request below, read by
// every backend call that render makes.
const requestClientHeaders = cache(() => ({
  current: {} as Record<string, string>,
}));
provideServerRequestHeaders(() => requestClientHeaders().current);

/**
 * Build an ApiClientFactory for server-side use (Server Components, server
 * actions, route handlers).
 *
 * This is the ONLY sanctioned way to construct an ApiClientFactory on the
 * server. It resolves a fresh access token via `getFreshAccessToken()`
 * (refreshing if the cookie's token is stale — a plain `session.session_token`
 * read cannot do this, and the session object no longer exposes the token at
 * all) and reads the active project from the `rh_active_project_id` cookie
 * (which `document.cookie` cannot see during SSR), threading both through so
 * every request carries `Authorization` and `X-Project-Id`. Building the
 * factory directly on the server would omit the project header and leak
 * cross-project data.
 *
 * Client components must NOT use this — they construct `ApiClientFactory`
 * directly (no token) and calls route through the `/api/backend` proxy.
 *
 * Ignores `refreshedCookie`: Server Component renders can't set cookies (only
 * a Route Handler or Server Action can), so a refresh performed here can't be
 * persisted — the next `/api/backend` proxy call (or navigation) catches the
 * cookie up. See `getFreshAccessToken()`'s docstring.
 *
 * Wrapped in `React.cache()` so multiple server components in the same RSC
 * render pass (e.g. layout.tsx + page.tsx) share a single token refresh and
 * factory instance.
 */
export const createServerApiFactory = cache(
  async (): Promise<ApiClientFactory> => {
    const incoming = await headers();
    requestClientHeaders().current = webClientHeaders(incoming);
    const [accessToken, projectId] = await Promise.all([
      getServerAccessToken(),
      getServerActiveProjectId(),
    ]);
    return new ApiClientFactory(accessToken ?? undefined, projectId);
  }
);

/** The render's fresh access token, resolved once per render. */
export const getServerAccessToken = cache(async (): Promise<string | null> => {
  const { accessToken } = await getFreshAccessToken({
    headers: await headers(),
  });
  return accessToken;
});

export interface ServerIdentity {
  userId: string;
  organizationId: string;
  /** When this browser last wrote something the lookup cache holds. */
  lookupVersion: string;
}

/**
 * The caller's user and organisation ids, read from the access token, plus
 * the lookup version the BFF stamps on writes; together they key the
 * cross-request lookup cache (`server-request-cache.ts`).
 */
export const getServerIdentity = cache(
  async (): Promise<ServerIdentity | null> => {
    const [accessToken, cookieStore] = await Promise.all([
      getServerAccessToken(),
      cookies(),
    ]);
    const claims = accessToken ? decodeJwtUser(accessToken) : null;
    if (!claims?.id || !claims.organization_id) return null;
    return {
      userId: claims.id,
      organizationId: claims.organization_id,
      lookupVersion: parseLookupVersion(
        cookieStore.get(LOOKUP_VERSION_COOKIE)?.value
      ),
    };
  }
);
