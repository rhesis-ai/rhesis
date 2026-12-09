import { BaseApiClient } from './base-client';
import { API_ENDPOINTS } from './config';
import type { DevSession, DevSessionPage } from './interfaces/dev-session';

const base = API_ENDPOINTS.devSessions;

/** A coding agent's sessions: the list, one session's page, approve, keep and discard. */
export class DevSessionsClient extends BaseApiClient {
  async list(limit = 100): Promise<DevSession[]> {
    return this.fetch<DevSession[]>(`${base}/?limit=${limit}`, {
      cache: 'no-store',
    });
  }

  async getPage(id: string): Promise<DevSessionPage> {
    return this.fetch<DevSessionPage>(
      `${base}/${encodeURIComponent(id)}/page`,
      { cache: 'no-store' }
    );
  }

  /** The developer approves the plan and budget. Refused for any token but a browser sign-in. */
  async approve(id: string): Promise<DevSession> {
    return this.fetch<DevSession>(
      `${base}/${encodeURIComponent(id)}/approval`,
      {
        method: 'POST',
      }
    );
  }

  async setStatus(id: string, status: string): Promise<DevSession> {
    return this.fetch<DevSession>(`${base}/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify({ status }),
    });
  }
}
