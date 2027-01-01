import { NextRequest } from 'next/server';
import { proxyToBackend } from '@/utils/backend-proxy';

export const dynamic = 'force-dynamic';

/** Set by the backend after an SSO sign-in (`SSO_ORG_COOKIE_NAME`). */
const SSO_ORG_COOKIE = 'rhesis-sso-org';

/**
 * Same-origin proxy for `GET /auth/providers` on the backend.
 *
 * Maps `/api/auth-config` → backend `/auth/providers` so the browser
 * makes a same-origin request, avoiding CORS when the frontend and
 * backend run on different origins. Passes on the organization of the last SSO
 * sign-in, so that its button is there without `?org=` in the address.
 */
export function GET(request: NextRequest) {
  const ssoOrg = request.cookies.get(SSO_ORG_COOKIE)?.value;
  return proxyToBackend(request, {
    backendPath: '/auth/providers',
    timeoutMs: 5000,
    ...(ssoOrg && {
      overrideHeaders: {
        cookie: `${SSO_ORG_COOKIE}=${encodeURIComponent(ssoOrg)}`,
      },
    }),
  });
}
