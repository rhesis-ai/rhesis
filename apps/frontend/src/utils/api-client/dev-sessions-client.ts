import { BaseApiClient } from './base-client';
import { API_ENDPOINTS } from './config';
import type { DevSession, DevSessionPage } from './interfaces/dev-session';

const base = API_ENDPOINTS.devSessions;

/** A coding agent's sessions: the list, one session's page, keep and discard. */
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

  async setStatus(id: string, status: string): Promise<DevSession> {
    return this.fetch<DevSession>(`${base}/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify({ status }),
    });
  }
}
