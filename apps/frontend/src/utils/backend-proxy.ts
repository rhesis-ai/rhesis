import { NextRequest, NextResponse } from 'next/server';
import {
  forgetOrganization,
  organizationWrittenBy,
} from '@/utils/organization-cache';
import {
  stampLookupVersion,
  writeChangesLookups,
} from '@/utils/server-request-cache';
import { LONG_REQUEST_LIMIT_SECONDS } from '@/constants/endpoint-timeout';
import { webClientHeaders } from '@/utils/provenance';
import { getServerBackendUrl } from '@/utils/url-resolver';

const DEFAULT_TIMEOUT_MS = 10_000;

/**
 * Path prefixes (relative to the backend, i.e. after stripping
 * `/api/backend`) whose upstream calls are synchronous but slow — the
 * backend doesn't send response headers until the whole operation (LLM
 * generation, file import, Garak scan) completes. These need a much longer
 * budget than the default 10s, which is sized for ordinary CRUD calls.
 */
const LONG_RUNNING_PATH_PREFIXES = [
  '/services/generate',
  // Connection checks can launch an MCP server and run an LLM agent.
  '/tools/test-connection',
  // Several calls to the provider, each allowed as long as the default budget.
  '/tools/connect/',
  '/import',
  // Listing the probes builds the whole garak corpus when the cache is cold, as
  // it is on a fresh pod. It is the first call the import drawer makes, and at
  // the default budget it 504s and the drawer comes up empty.
  '/garak/probes',
  '/garak/import',
  '/garak/generate',
  '/garak/sync',
  '/explorer/import',
  '/explorer/export',
];

/**
 * Same idea, but for paths with a test-set id in the middle
 * (`/explorer/{id}/suggestion_pipeline`), where a prefix match can't work.
 */
const LONG_RUNNING_PATH_SUFFIXES = [
  '/suggestion_pipeline',
  '/generate_outputs',
  '/evaluate',
  '/load-initial-data',
  // Rewrites a whole metric from its reviews in one generation call, and holds
  // the response until the model answers.
  '/tuning/improve',
  // Endpoint invocation calls out to an external service; the backend allows
  // 30s (or a custom timeout_seconds) for the downstream HTTP round-trip.
  '/invoke',
  // In-place test execution invokes an endpoint and optionally evaluates
  // metrics, so it needs the same long budget as /invoke.
  '/execute',
];

const LONG_RUNNING_TIMEOUT_MS = LONG_REQUEST_LIMIT_SECONDS * 1000;

/**
 * Responses the browser may keep. Everything else is `no-store`: most of the API
 * is per-user and changes as people work. Exchange rates are global and the
 * backend already caches them for a day, yet the shell asked for them on every
 * full page load.
 */
const BROWSER_CACHEABLE: Record<string, string> = {
  '/services/exchange-rates': 'private, max-age=3600',
};

/** The `Cache-Control` the proxy sends back for a backend response. */
export function cacheControlFor(
  method: string,
  pathname: string,
  status: number
): string {
  if (method !== 'GET' || status !== 200) return 'no-store';
  return BROWSER_CACHEABLE[pathname] ?? 'no-store';
}

/** Saving a metric waits for a model to review its code, and for one run of it. */
function savesMetric(pathname: string, method: string): boolean {
  return method === 'POST'
    ? /^\/metrics\/?$/.test(pathname)
    : method === 'PUT' && /^\/metrics\/[^/]+\/?$/.test(pathname);
}

/** Pick the timeout budget for a call to a backend-relative pathname. */
export function resolveTimeoutMs(pathname: string, method = 'GET'): number {
  const isLongRunning =
    LONG_RUNNING_PATH_PREFIXES.some(prefix => pathname.startsWith(prefix)) ||
    // Tool extraction can wait for MCP startup and model calls.
    /^\/tools\/[^/]+\/(?:extract|reconnect)$/.test(pathname) ||
    // Endpoint test calls make the same round-trip as /invoke, with the endpoint's timeout.
    /^\/endpoints\/(?:[^/]+\/)?test$/.test(pathname) ||
    // Trying a metric's code runs it, and writing it is a generation call.
    /^\/metrics\/code\/(?:try|generate)$/.test(pathname) ||
    savesMetric(pathname, method) ||
    // A requirement review is one generation call.
    /^\/requirements\/[^/]+\/review$/.test(pathname) ||
    LONG_RUNNING_PATH_SUFFIXES.some(suffix => pathname.endsWith(suffix));
  return isLongRunning ? LONG_RUNNING_TIMEOUT_MS : DEFAULT_TIMEOUT_MS;
}

/** The backend's OAuth handshake cookie (Starlette `SessionMiddleware`). */
export const OAUTH_COOKIE_NAME = 'rhesis-oauth';

/**
 * Top-level GET navigations that start or finish an OAuth/SSO login: the
 * button click, the shared SSO link, and the IdP's redirect back.
 */
export function isOAuthNavigation(method: string, pathname: string): boolean {
  return (
    method === 'GET' &&
    (pathname.startsWith('/auth/login/') ||
      pathname === '/auth/callback' ||
      pathname.startsWith('/auth/sso/'))
  );
}

/**
 * Whether the OAuth handshake cookie may cross the proxy on this call. Only
 * the handshake and logout need it; anywhere else the backend must never see
 * it, because the backend reads a `user_id` in it as a login.
 */
export function carriesOAuthCookie(method: string, pathname: string): boolean {
  return (
    isOAuthNavigation(method, pathname) ||
    (method === 'GET' && pathname === '/auth/logout')
  );
}

/** The `rhesis-oauth` cookie from an incoming `Cookie` header, if present. */
function oauthCookie(cookieHeader: string | null): string | null {
  if (!cookieHeader) return null;
  for (const part of cookieHeader.split(';')) {
    const [name, ...value] = part.trim().split('=');
    if (name === OAUTH_COOKIE_NAME) return `${name}=${value.join('=')}`;
  }
  return null;
}

const FORWARDED_REQUEST_HEADERS = [
  'authorization',
  'content-type',
  'accept',
  'accept-language',
  'user-agent',
  // Active project scope — must be forwarded so requests routed through the
  // proxy stay project-isolated instead of falling back to org-wide access.
  'x-project-id',
];

const FORWARDED_RESPONSE_HEADERS = [
  'content-type',
  'content-disposition',
  'content-length',
  'location',
  // Pagination / listing metadata read directly by client grids.
  'x-total-count',
  'access-control-expose-headers',
];

const REDIRECT_STATUSES = new Set([301, 302, 303, 307, 308]);

/**
 * Max backend-origin redirects to follow server-side before giving up. A
 * trailing-slash normalization is a single hop; anything beyond a couple
 * indicates a misconfigured loop, so cap low.
 */
const MAX_BACKEND_REDIRECTS = 5;

/**
 * Resolve a `Location` header against the current URL and return it only if
 * it points back at the backend itself. Same-origin redirects are followed
 * server-side (see `proxyToBackend`); cross-origin ones (e.g. an S3 presigned
 * URL) return `null` here so they pass through to the browser untouched.
 */
function resolveSameOriginRedirect(
  location: string | null,
  currentUrl: URL,
  backendOrigin: string
): URL | null {
  if (!location) return null;
  let locationUrl: URL;
  try {
    locationUrl = new URL(location, currentUrl);
  } catch {
    return null;
  }
  return locationUrl.origin === backendOrigin ? locationUrl : null;
}

interface ProxyOptions {
  /** Backend-relative path to call, e.g. `/files/123`. */
  backendPath: string;
  /**
   * Upstream fetch timeout in milliseconds. Defaults to `resolveTimeoutMs`
   * based on the resolved backend path, so long-running operations
   * (generation, import, Garak) automatically get a longer budget without
   * every call site having to know about it.
   */
  timeoutMs?: number;
  /**
   * Headers to set on the upstream request in addition to (and overriding)
   * whatever was forwarded from the incoming request. Used by the
   * `/api/backend` BFF route to inject a server-resolved `Authorization`
   * header without the client ever supplying one.
   */
  overrideHeaders?: Record<string, string>;
}

/**
 * Runtime proxy to the backend.
 *
 * Reads `BACKEND_URL` via `getServerBackendUrl()` on every request so the
 * same Docker image works across local / dev / stg / prd without build args.
 * All query parameters, relevant request headers, and response headers are
 * forwarded.
 *
 * Redirects that point back at the backend (e.g. FastAPI's trailing-slash
 * enforcement) are followed here, server-side, so the injected
 * `Authorization` header is reapplied on each hop and the browser never has
 * to follow them. Returning such a redirect to the browser instead would
 * both drop the auth header on the follow-up request and ping-pong forever
 * between Next.js (strips the trailing slash) and FastAPI (adds it back).
 * Cross-origin redirects (e.g. an S3 presigned URL) are NOT followed — they
 * pass through so the browser can follow them directly.
 */
export async function proxyToBackend(
  request: NextRequest,
  options: ProxyOptions
): Promise<NextResponse> {
  const { backendPath: pathname, overrideHeaders } = options;
  const timeoutMs =
    options.timeoutMs ?? resolveTimeoutMs(pathname, request.method);
  const target = new URL(pathname, getServerBackendUrl());

  // `append`, not `set`: repeated query keys (e.g. `?id=a&id=b`) must survive
  // the copy — `set` would collapse them to the last value.
  request.nextUrl.searchParams.forEach((value, key) => {
    target.searchParams.append(key, value);
  });

  const headers: Record<string, string> = {};
  for (const name of FORWARDED_REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value) headers[name] = value;
  }
  // The browser's host, for the backend's loopback-alias and quick-start checks.
  // Not X-Forwarded-Proto: the backend copies that into its scheme, and its own
  // redirects would then leave the backend origin this proxy follows.
  headers['x-forwarded-host'] = request.nextUrl.host;
  const withOAuthCookie = carriesOAuthCookie(request.method, pathname);
  if (withOAuthCookie) {
    const cookie = oauthCookie(request.headers.get('cookie'));
    if (cookie) headers.cookie = cookie;
    // The login routes record it as `original_frontend` for the redirect back.
    const referer = request.headers.get('referer');
    if (referer) headers.referer = referer;
  }
  Object.assign(headers, webClientHeaders(request.headers), overrideHeaders);

  const hasBody = request.method !== 'GET' && request.method !== 'HEAD';
  // Buffer the body once so it can be replayed if we follow a 307/308 (which,
  // unlike 303, preserve method and body) to a backend-origin redirect target.
  const bodyBuffer = hasBody ? await request.arrayBuffer() : undefined;
  const backendOrigin = new URL(getServerBackendUrl()).origin;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);

  try {
    let currentUrl = target;
    let upstream = await fetch(currentUrl, {
      method: request.method,
      headers,
      body: bodyBuffer,
      cache: 'no-store',
      signal: controller.signal,
      redirect: 'manual',
    });

    // Follow backend-origin redirects here rather than handing them to the
    // browser (see the function-level comment for why).
    for (let hop = 0; hop < MAX_BACKEND_REDIRECTS; hop++) {
      if (!REDIRECT_STATUSES.has(upstream.status)) break;
      const next = resolveSameOriginRedirect(
        upstream.headers.get('location'),
        currentUrl,
        backendOrigin
      );
      if (!next) break;
      // Cancel the redirect body so the connection can be reused.
      await upstream.body?.cancel();
      currentUrl = next;
      upstream = await fetch(currentUrl, {
        method: request.method,
        headers,
        body: bodyBuffer,
        cache: 'no-store',
        signal: controller.signal,
        redirect: 'manual',
      });
    }

    const writtenOrganization = organizationWrittenBy(request.method, pathname);
    if (writtenOrganization && upstream.ok) {
      // The root layout caches the organisation across requests; see the module.
      forgetOrganization(writtenOrganization);
    }
    const responseHeaders: Record<string, string> = {
      'cache-control': cacheControlFor(
        request.method,
        pathname,
        upstream.status
      ),
    };
    for (const name of FORWARDED_RESPONSE_HEADERS) {
      const value = upstream.headers.get(name);
      if (value) responseHeaders[name] = value;
    }

    // Stream the upstream body straight through instead of buffering it.
    // This is required for NDJSON/SSE endpoints (test generation) that the
    // client reads incrementally via `response.body.getReader()` — buffering
    // here would defeat live streaming and hold the whole payload in memory.
    // It's also what lets `clearTimeout` below bound only "time to first
    // byte" rather than the full body transfer for long-running responses.
    const body =
      upstream.status === 204 || upstream.status === 304 ? null : upstream.body;

    const response = new NextResponse(body, {
      status: upstream.status,
      headers: responseHeaders,
    });
    if (upstream.ok && writeChangesLookups(request.method, pathname)) {
      // The layouts cache these lookups across requests; see the module.
      stampLookupVersion(response);
    }
    if (withOAuthCookie) {
      // One header per cookie: a combined `get('set-cookie')` breaks on `Expires=` commas.
      for (const cookie of upstream.headers.getSetCookie()) {
        response.headers.append('set-cookie', cookie);
      }
    }
    return response;
  } catch (error) {
    const isTimeout =
      error instanceof DOMException && error.name === 'AbortError';
    console.error(
      `[backend-proxy] ${request.method} ${target.toString()} ` +
        `${isTimeout ? 'timed out' : 'failed'}:`,
      error
    );
    return NextResponse.json(
      {
        error: isTimeout ? 'Backend request timed out' : 'Backend unreachable',
      },
      { status: isTimeout ? 504 : 502 }
    );
  } finally {
    clearTimeout(timeout);
  }
}
