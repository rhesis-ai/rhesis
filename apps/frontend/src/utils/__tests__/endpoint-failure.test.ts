import {
  endpointFailureOf,
  endpointFailureOfResponse,
} from '../endpoint-failure';
import type { TestOutput } from '@/utils/api-client/interfaces/test-results';
import outputs from '../../../../../tests/fixtures/test_outputs.json';

const OUTPUTS = outputs as unknown as Record<string, TestOutput>;
const SAFEGUARDING_BODY = '{"detail":"Blocked by safeguarding policy"}';

describe('endpointFailureOf', () => {
  it("reads the failed turn's error, with the backend's message as summary", () => {
    const failure = endpointFailureOf(OUTPUTS.failed_turn_output);

    expect(failure).toEqual({
      statusCode: 500,
      errorType: 'http_error',
      reason: undefined,
      message: 'Internal Server Error',
      responseBody: '{"detail": "db down"}',
      summary: 'Endpoint returned HTTP 500: Internal Server Error',
    });
  });

  it('reads a failure recorded with no turn', () => {
    const failure = endpointFailureOf({
      turns: [],
      stop_reason: 'error',
      error: {
        kind: 'endpoint',
        message: 'Endpoint returned HTTP 403',
        failure: {
          message: 'Forbidden',
          status_code: 403,
          response_content: SAFEGUARDING_BODY,
        },
      },
    });

    expect(failure?.statusCode).toBe(403);
    expect(failure?.responseBody).toBe(SAFEGUARDING_BODY);
  });

  it("falls back to the error's own message without details", () => {
    const failure = endpointFailureOf({
      turns: [],
      stop_reason: 'error',
      error: { kind: 'endpoint', message: 'The endpoint timed out' },
    });

    expect(failure).toEqual({
      message: 'The endpoint timed out',
      summary: 'The endpoint timed out',
    });
  });

  it('is null for errors that are not the endpoint, and for answers', () => {
    expect(endpointFailureOf(OUTPUTS.not_run_output)).toBeNull();
    expect(endpointFailureOf(OUTPUTS.one_turn_output)).toBeNull();
    expect(endpointFailureOf(undefined)).toBeNull();
    expect(endpointFailureOf(null)).toBeNull();
  });
});

describe('endpointFailureOfResponse', () => {
  it('reads the status code, reason and response body', () => {
    const failure = endpointFailureOfResponse({
      output: `HTTP 400 error from endpoint: Bad Request. Response content: ${SAFEGUARDING_BODY}`,
      error: 'HTTP 400 error from endpoint',
      error_type: 'http_error',
      status_code: 400,
      reason: 'Bad Request',
      response_content: SAFEGUARDING_BODY,
    });

    expect(failure?.statusCode).toBe(400);
    expect(failure?.reason).toBe('Bad Request');
    expect(failure?.responseBody).toBe(SAFEGUARDING_BODY);
    // The invoker's text already names the status, so the summary doesn't repeat it.
    expect(failure?.summary.match(/400/g)).toHaveLength(1);
  });

  it('accepts a status code sent as a string', () => {
    const failure = endpointFailureOfResponse({
      error: 'rejected',
      error_type: 'http_error',
      status_code: '429',
    });

    expect(failure?.statusCode).toBe(429);
  });

  it('falls back to response_body from older invokers', () => {
    const failure = endpointFailureOfResponse({
      error: 'ws rejected',
      error_type: 'websocket_connection_error',
      status_code: 403,
      response_body: '{"detail":"forbidden"}',
    });

    expect(failure?.responseBody).toBe('{"detail":"forbidden"}');
  });

  it.each(['sdk_function_error', 'sdk_timeout', 'network_error'])(
    'detects %s, which carries no status',
    errorType => {
      const failure = endpointFailureOfResponse({
        output: `failure: ${errorType}`,
        error: errorType,
        error_type: errorType,
      });

      expect(failure?.statusCode).toBeUndefined();
      expect(failure?.summary).toContain('an error');
    }
  );

  it('is null for an answer, even one with its own "error" field', () => {
    expect(endpointFailureOfResponse({ output: 'answered' })).toBeNull();
    expect(
      endpointFailureOfResponse({ output: 'an answer', error: 'mapped field' })
    ).toBeNull();
    expect(endpointFailureOfResponse(undefined)).toBeNull();
  });
});
