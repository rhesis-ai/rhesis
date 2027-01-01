import { DEFAULT_AUTHENTICATED_PATH } from '@/constants/paths';

/** Query parameter that carries the post-login destination. */
export const RETURN_TO_PARAM = 'return_to';

/** Query parameter that asks the identity provider for another account. */
export const SWITCH_ACCOUNT_PARAM = 'switch_account';

// Placeholder origin used only to parse the value; never navigated to.
const PARSE_BASE = 'https://return-to.invalid';

// Browsers read "\" as "/" and drop tab/newline, so "/\host" or "/<TAB>/host"
// would leave the origin. Reject them instead of normalising.
const UNSAFE_CHARS = /[\u0000-\u001F\u007F\\]/;

/**
 * Returns `value` when it is a same-origin relative path, otherwise
 * `fallback`. Use for every post-login redirect target taken from the URL.
 */
export function safeReturnTo(
  value: string | null | undefined,
  fallback: string = DEFAULT_AUTHENTICATED_PATH
): string {
  if (typeof value !== 'string') return fallback;
  if (!value.startsWith('/') || value.startsWith('//')) return fallback;
  if (UNSAFE_CHARS.test(value)) return fallback;

  try {
    const url = new URL(value, PARSE_BASE);
    if (url.origin !== PARSE_BASE) return fallback;
    // Dot segments are resolved by now and can leave "//host" behind. The backend
    // refuses an empty segment anywhere, so this does too.
    if (url.pathname.includes('//')) return fallback;
    return `${url.pathname}${url.search}${url.hash}`;
  } catch {
    return fallback;
  }
}

/** `path` with the post-login destination added, when there is one. */
export function withReturnTo(
  path: string,
  returnTo: string | null | undefined
): string {
  if (!returnTo) return path;
  const query = new URLSearchParams({
    [RETURN_TO_PARAM]: safeReturnTo(returnTo),
  });
  return `${path}${path.includes('?') ? '&' : '?'}${query}`;
}

/**
 * Full-page navigation to `value` when it is a same-origin path, otherwise to
 * the default page. A function so tests can mock it.
 */
export function goToReturnTo(value: string | null | undefined): void {
  window.location.assign(safeReturnTo(value));
}
