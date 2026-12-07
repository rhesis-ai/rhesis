import { BaseApiClient } from './base-client';
import type {
  AuthorizePreviewResponse,
  AuthorizeRedirect,
  AuthorizeRequest,
  CloudLinkStart,
  OAuthGrant,
} from './interfaces/oauth';

const OAUTH_PATH = '/oauth';
const CLOUD_LINK_PATH = '/platform/cloud_link';

const JSON_HEADERS = { 'Content-Type': 'application/json' };

/** The browser side of the OAuth server: consent, signed-in apps and cloud link. */
export class OAuthClient extends BaseApiClient {
  async previewAuthorize(
    request: AuthorizeRequest
  ): Promise<AuthorizePreviewResponse> {
    return this.fetch<AuthorizePreviewResponse>(
      `${OAUTH_PATH}/authorize/preview`,
      { method: 'POST', headers: JSON_HEADERS, body: JSON.stringify(request) }
    );
  }

  async decideAuthorize(
    request: AuthorizeRequest,
    approve: boolean
  ): Promise<AuthorizeRedirect> {
    return this.fetch<AuthorizeRedirect>(`${OAUTH_PATH}/authorize/decision`, {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify({ ...request, approve }),
    });
  }

  async listGrants(): Promise<OAuthGrant[]> {
    return this.fetch<OAuthGrant[]>(`${OAUTH_PATH}/grants`);
  }

  async revokeGrant(grantId: string): Promise<void> {
    await this.fetch<void>(
      `${OAUTH_PATH}/grants/${encodeURIComponent(grantId)}`,
      { method: 'DELETE' }
    );
  }

  /** Starts signing this instance in to Rhesis cloud. 404 when the instance has it turned off. */
  async startCloudLink(): Promise<CloudLinkStart> {
    return this.fetch<CloudLinkStart>(`${CLOUD_LINK_PATH}/start`, {
      method: 'POST',
    });
  }
}
