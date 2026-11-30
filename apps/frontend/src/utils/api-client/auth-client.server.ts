import { decodeJwtUser } from '@/auth';
import { serverFetch } from '../server-fetch';
import { cachedAcrossRequests } from '../server-request-cache';
import type { TermsStatus } from './auth-client';

const TERMS_TTL_MS = 5 * 60_000;

/**
 * Server-side fetch of `GET /auth/terms-status`. Called once from the
 * `(protected)` layout so `TermsAcceptanceGate` can render its decision on
 * first paint without a client-side round trip.
 *
 * Returns `null` on any failure — the client falls back to its own fetch.
 */
export async function fetchTermsStatusServer(
  accessToken: string
): Promise<TermsStatus | null> {
  const load = async (): Promise<TermsStatus | null> => {
    const response = await serverFetch('/auth/terms-status', { accessToken });
    if (!response.ok) return null;
    const data = await response.json();
    return {
      terms_accepted: Boolean(data.terms_accepted),
      has_prior_acceptance: Boolean(data.has_prior_acceptance),
    };
  };
  try {
    const userId = decodeJwtUser(accessToken)?.id;
    if (!userId) return await load();
    // Only an accepted answer is kept: a pending one must be re-asked so the
    // gate closes as soon as the user accepts.
    return await cachedAcrossRequests(
      `terms-status:${userId}`,
      TERMS_TTL_MS,
      load,
      status => status?.terms_accepted === true
    );
  } catch {
    return null;
  }
}
