import type { AuthorizeRequestParam } from '@/constants/oauth';

/** The authorize query parameters, as strings. Absent ones are left out. */
export type AuthorizeRequest = Partial<Record<AuthorizeRequestParam, string>>;

export interface OAuthClientInfo {
  id: string;
  name: string;
  uri: string | null;
  first_party: boolean;
}

/** A valid request, ready for the user to decide. */
export interface AuthorizePreview {
  client: OAuthClientInfo;
  redirect_uri: string;
  scopes: string[];
}

/** Send the browser here now: a code, or an error the client should get. */
export interface AuthorizeRedirect {
  redirect_to: string;
}

export type AuthorizePreviewResponse = AuthorizePreview | AuthorizeRedirect;

export interface OAuthGrant {
  id: string;
  client_id: string;
  client_name: string;
  scope: string;
  created_at: string;
  last_used_at: string | null;
}

export interface CloudLinkStart {
  authorize_url: string;
}

export function isAuthorizeRedirect(
  response: AuthorizePreviewResponse
): response is AuthorizeRedirect {
  return 'redirect_to' in response;
}
