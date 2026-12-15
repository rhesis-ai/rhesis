import { BaseApiClient } from './base-client';
import { API_ENDPOINTS } from './config';
import type { ApprovalMode } from '@/constants/dev-sessions';
import type { DevSession, DevSessionPage } from './interfaces/dev-session';

const base = API_ENDPOINTS.devSessions;
const path = (id: string, rest = '') =>
  `${base}/${encodeURIComponent(id)}${rest}`;

/** A coding agent's sessions: the list, one session's page, approve, keep and discard. */
export class DevSessionsClient extends BaseApiClient {
  async list(): Promise<DevSession[]> {
    return this.fetch<DevSession[]>(`${base}/?limit=100`, {
      cache: 'no-store',
    });
  }

  async getPage(id: string): Promise<DevSessionPage> {
    return this.fetch<DevSessionPage>(path(id, '/page'), { cache: 'no-store' });
  }

  /** Approves the budget and plan the developer saw. Only a browser sign-in may. */
  async approve(
    id: string,
    seen: { budget_usd: number; plan_fingerprint: string }
  ): Promise<DevSession> {
    return this.fetch<DevSession>(path(id, '/approval'), {
      method: 'POST',
      body: JSON.stringify(seen),
    });
  }

  async setApprovalMode(id: string, mode: ApprovalMode): Promise<DevSession> {
    return this.fetch<DevSession>(path(id, '/approval_mode'), {
      method: 'PUT',
      body: JSON.stringify({ approval_mode: mode }),
    });
  }

  async setStatus(id: string, status: string): Promise<DevSession> {
    return this.fetch<DevSession>(path(id), {
      method: 'PATCH',
      body: JSON.stringify({ status }),
    });
  }
}
