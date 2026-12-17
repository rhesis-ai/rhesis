import { getApiErrorMessage } from '@/utils/error-utils';

interface ErrorWithData {
  status?: number;
  data?: Record<string, unknown>;
}

function errorData(error: unknown): ErrorWithData {
  if (error && typeof error === 'object') return error as ErrorWithData;
  return {};
}

/** The HTTP status a `BaseApiClient` call failed with, if it got a response. */
export function errorStatus(error: unknown): number | undefined {
  return errorData(error).status;
}

/**
 * A readable message for a failed OAuth call. The backend answers a bad
 * request with RFC 6749 `{error, error_description}`; anything else (a network
 * failure, a server error) falls back to `fallback`.
 */
export function oauthErrorMessage(error: unknown, fallback: string): string {
  const data = errorData(error).data;
  const description = data?.error_description;
  if (typeof description === 'string' && description) return description;
  if (errorStatus(error) === undefined) return fallback;
  return getApiErrorMessage(error, fallback);
}
