/**
 * Where to go after a tool was approved, when that is not the Tools page.
 *
 * Stored per approval, under the `state` the provider sends back, so an
 * abandoned one never decides where a later one ends.
 */
const PREFIX = 'tool-connect-return:';

export function returnAfterConnect(authorizeUrl: string, path: string): void {
  const state = new URL(authorizeUrl).searchParams.get('state');
  if (state) sessionStorage.setItem(PREFIX + state, path);
}

export function connectReturnPath(state: string | null): string | null {
  return state ? sessionStorage.getItem(PREFIX + state) : null;
}
