/**
 * Expected tool calls, which the Tool Call Trajectory metric compares runs with. Mirrors
 * the SDK's `ExpectedToolCall`; a test keeps them on its turns' and its own `expect`.
 */

// TODO(unified-tests): the old field, read only by the legacy read in test-spec-api.ts.
const EXPECTED_TOOL_CALLS_KEY = 'expected_tool_calls';

export interface ExpectedToolCall {
  name: string;
  /** Only the keys that matter. Null or missing means any arguments. */
  arguments?: Record<string, unknown> | null;
}

/** GET /telemetry/traces/{trace_id}/tool_calls */
export interface TraceToolCalls {
  /** The whole run's calls. */
  tool_calls: ExpectedToolCall[];
  /** Each turn's calls; null on a trace that isn't a conversation. */
  per_turn: ExpectedToolCall[][] | null;
  turns: number;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function asCalls(value: unknown): ExpectedToolCall[] | null {
  if (!Array.isArray(value)) return null;
  return value
    .filter(
      (item): item is Record<string, unknown> =>
        isRecord(item) && typeof item.name === 'string'
    )
    .map(item => ({
      name: item.name as string,
      arguments: isRecord(item.arguments) ? item.arguments : null,
    }));
}

/** A test's expected tool calls, or null when it sets none. */
export function readExpectedToolCalls(
  config: unknown
): ExpectedToolCall[] | null {
  return isRecord(config) ? asCalls(config[EXPECTED_TOOL_CALLS_KEY]) : null;
}

/** The same calls, expecting any arguments. */
export function withoutArguments(
  calls: ExpectedToolCall[]
): ExpectedToolCall[] {
  return calls.map(call => ({ name: call.name }));
}
