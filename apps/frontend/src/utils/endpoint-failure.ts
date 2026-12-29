/**
 * Reading a failed call to the target: from a result's `test_output.error`, or from the raw
 * response an endpoint test returns.
 */

import {
  ERROR_KIND,
  type EndpointFailure,
  type TestOutput,
} from '@/utils/api-client/interfaces/test-results';
import { MESSAGE_ROLE } from '@/utils/api-client/interfaces/test-spec';

export interface EndpointFailureSummary {
  /** HTTP status, when the failure carried one. Absent for SDK/connector and network errors. */
  statusCode?: number;
  /** Invoker category, e.g. `http_error`, `sdk_timeout`, `network_error`. */
  errorType?: string;
  /** HTTP reason phrase, e.g. "Bad Request". */
  reason?: string;
  /** The target's own words about why it refused. */
  message: string;
  /** The target's raw response body, which is usually where the real reason is. */
  responseBody?: string;
  /** One-line summary suitable for a tooltip or a banner heading. */
  summary: string;
}

type RawOutput = Record<string, unknown>;

function asNumber(value: unknown): number | undefined {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  // Status codes arrive as strings from some invokers.
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : undefined;
  }
  return undefined;
}

function asString(value: unknown): string | undefined {
  return typeof value === 'string' && value.trim() !== '' ? value : undefined;
}

function buildSummary(statusCode: number | undefined, message: string): string {
  const label = statusCode !== undefined ? `HTTP ${statusCode}` : 'an error';
  const base = `Endpoint returned ${label}`;
  if (!message) return base;
  // The invoker's text usually already names the status; don't say it twice.
  if (statusCode !== undefined && message.includes(String(statusCode))) {
    return message;
  }
  return `${base}: ${message}`;
}

function summarise(
  failure: EndpointFailure,
  summary?: string
): EndpointFailureSummary {
  const statusCode = asNumber(failure.status_code);
  const message = asString(failure.message) ?? '';
  return {
    statusCode,
    errorType: asString(failure.error_type),
    reason: asString(failure.reason),
    message,
    responseBody: asString(failure.response_content),
    summary: summary || buildSummary(statusCode, message),
  };
}

/** The endpoint failure that made a result an Error, or `null` when none did. */
export function endpointFailureOf(
  output: TestOutput | undefined | null
): EndpointFailureSummary | null {
  const error = output?.error;
  if (!error || error.kind !== ERROR_KIND.ENDPOINT) return null;
  const place = error.place;
  const failure =
    (place !== null && place !== undefined
      ? output.messages?.find(
          m => m.role === MESSAGE_ROLE.ASSISTANT && m.place === place
        )?.error
      : undefined) ?? error.failure;
  if (!failure) {
    return { message: error.message, summary: error.message };
  }
  return summarise(failure, error.message);
}

/**
 * Whether an endpoint test's raw response is an invoker failure. `error_type` is required
 * alongside `error` so a target whose own response has an `error` field isn't taken for one.
 */
function isFailureShape(output: RawOutput): boolean {
  if (output.error_type === 'http_error') return true;
  const statusCode = asNumber(output.status_code);
  if (output.error && statusCode !== undefined && statusCode >= 400)
    return true;
  return Boolean(output.error) && Boolean(output.error_type);
}

/**
 * The failure in an endpoint test's raw response, which comes back as a 200 with the
 * invoker's flat error fields, or `null` when the call went through.
 */
export function endpointFailureOfResponse(
  response: RawOutput | undefined | null
): EndpointFailureSummary | null {
  if (!response || !isFailureShape(response)) return null;
  return summarise({
    message:
      asString(response.output) ??
      asString(response.message) ??
      asString(response.error) ??
      '',
    error_type: asString(response.error_type),
    status_code: asNumber(response.status_code),
    reason: asString(response.reason),
    response_content: asString(response.response_content),
  });
}
