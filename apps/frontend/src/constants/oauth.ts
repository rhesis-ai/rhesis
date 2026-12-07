/** Frontend page the backend advertises as its OAuth `authorization_endpoint`. */
export const OAUTH_AUTHORIZE_PATH = '/oauth/authorize';

/** Mirrors the backend `OAuthScope` enum. */
export const OAuthScope = {
  FULL: 'full',
  READ: 'read',
  MODELS: 'models',
} as const;

export type OAuthScope = (typeof OAuthScope)[keyof typeof OAuthScope];

/** One sentence per scope, shown on the consent page. */
export const OAUTH_SCOPE_DESCRIPTIONS: Record<OAuthScope, string> = {
  [OAuthScope.FULL]: 'Read and change everything you can in your organization',
  [OAuthScope.READ]: 'Read everything you can see in your organization',
  [OAuthScope.MODELS]:
    "Let the Rhesis instance on this computer use your account's models",
};

/** Short labels for the signed-in apps list. */
export const OAUTH_SCOPE_LABELS: Record<OAuthScope, string> = {
  [OAuthScope.FULL]: 'Full access',
  [OAuthScope.READ]: 'Read only',
  [OAuthScope.MODELS]: 'Models only',
};

export function isOAuthScope(value: string): value is OAuthScope {
  return Object.values<string>(OAuthScope).includes(value);
}

/** Query parameters of an authorize request, forwarded as-is to the backend. */
export const AUTHORIZE_REQUEST_PARAMS = [
  'client_id',
  'redirect_uri',
  'response_type',
  'code_challenge',
  'code_challenge_method',
  'state',
  'scope',
  'resource',
] as const;

export type AuthorizeRequestParam = (typeof AUTHORIZE_REQUEST_PARAMS)[number];

/** Set by the backend's cloud link callback when it sends the browser back to the Models page. */
export const CLOUD_LINK_RESULT_PARAM = 'cloud_link';

export const CloudLinkResult = {
  LINKED: 'linked',
  FAILED: 'failed',
} as const;

/** `?link=cloud` on the Models page asks for the cloud sign-in (e.g. from `rhesis link-cloud`). */
export const LINK_INTENT_PARAM = 'link';
export const LINK_INTENT_CLOUD = 'cloud';
