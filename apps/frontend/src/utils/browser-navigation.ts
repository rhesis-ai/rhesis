// URL.hostname keeps the brackets on IPv6 ("[::1]"); the backend's urlsplit drops them.
const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '[::1]']);

/**
 * Whether a URL from a sign-in flow is safe to send the browser to: https, or http
 * on this computer. Anything else (`javascript:`, `data:`, app schemes) is refused,
 * whatever the server said.
 */
export function isSafeRedirect(url: string): boolean {
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return false;
  }
  if (parsed.username || parsed.password) return false;
  if (parsed.protocol === 'https:') return true;
  return parsed.protocol === 'http:' && LOOPBACK_HOSTS.has(parsed.hostname);
}

/**
 * Full-page navigation, including to other origins. Returns false and stays put
 * when the URL is not safe. A function so tests can mock it.
 */
export function navigateTo(url: string): boolean {
  if (!isSafeRedirect(url)) return false;
  window.location.assign(url);
  return true;
}
