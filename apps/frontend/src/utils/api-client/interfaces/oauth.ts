import type { AuthorizeRequestParam } from '@/constants/oauth';

/** The authorize query parameters, as strings. Absent ones are left out. */
export type AuthorizeRequest = Partial<Record<AuthorizeRequestParam, string>>;

export interface OAuthClientInfo {
  id: string;
  /** Host of the client's id: the one name a client can't choose for itself. */
  host: string;
  name: string;
  uri: string | null;
  first_party: boolean;
}

/** The account the app would get to use. */
export interface OAuthAccount {
  email: string;
  organization: string | null;
}

/** A valid request, ready for the user to decide. */
export interface AuthorizePreview {
  account: OAuthAccount;
  client: OAuthClientInfo;
  redirect_uri: string;
  scopes: string[];
}

/**
 * A code, or an error the client should get. From preview, the page goes there on
 * its own only for first-party clients; for others it shows the error and a link.
 */
export interface AuthorizeRedirect {
  redirect_to: string;
  error?: string;
  first_party?: boolean;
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
