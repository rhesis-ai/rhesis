/**
 * Expected tool calls on a test's `test_configuration`, which the Tool Call Trajectory
 * metric compares runs with. Mirrors the backend's `ExpectedToolCall`.
 */

/** Where a test keeps its expected tool calls in `test_configuration`. */
export const EXPECTED_TOOL_CALLS_KEY = 'expected_tool_calls';
/** A multi-turn test's calls turn by turn: item i is turn i+1's, null where it doesn't say. */
export const EXPECTED_TOOL_CALLS_PER_TURN_KEY = 'expected_tool_calls_per_turn';
/** The backend's cap on turns in `expected_tool_calls_per_turn`. */
export const MAX_EXPECTED_TURNS = 50;

export interface ExpectedToolCall {
  name: string;
  /** Only the keys that matter. Null or missing means any arguments. */
  arguments?: Record<string, unknown> | null;
}

/** One list per turn; null where the test sets no expectation for that turn. */
export type ExpectedToolCallsPerTurn = Array<ExpectedToolCall[] | null>;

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

/** A multi-turn test's calls per turn, or null when it sets none. */
export function readExpectedToolCallsPerTurn(
  config: unknown
): ExpectedToolCallsPerTurn | null {
  if (!isRecord(config)) return null;
  const turns = config[EXPECTED_TOOL_CALLS_PER_TURN_KEY];
  return Array.isArray(turns) ? turns.map(turn => asCalls(turn)) : null;
}

/** The call as the backend stores it: no `arguments` key means any arguments. */
function stored(call: ExpectedToolCall): ExpectedToolCall {
  return call.arguments
    ? { name: call.name, arguments: call.arguments }
    : { name: call.name };
}

/**
 * `config` with its expected tool calls replaced. Every other key is kept, since the
 * update replaces the whole object. Null removes the expectation.
 */
export function withExpectedToolCalls(
  config: Record<string, unknown> | null | undefined,
  expectation:
    | { calls: ExpectedToolCall[] | null }
    | { perTurn: ExpectedToolCallsPerTurn | null }
): Record<string, unknown> {
  const next: Record<string, unknown> = { ...(config ?? {}) };
  if ('calls' in expectation) {
    if (expectation.calls === null) delete next[EXPECTED_TOOL_CALLS_KEY];
    else next[EXPECTED_TOOL_CALLS_KEY] = expectation.calls.map(stored);
    return next;
  }
  if (expectation.perTurn === null || expectation.perTurn.length === 0) {
    delete next[EXPECTED_TOOL_CALLS_PER_TURN_KEY];
  } else {
    next[EXPECTED_TOOL_CALLS_PER_TURN_KEY] = expectation.perTurn.map(turn =>
      turn === null ? null : turn.map(stored)
    );
  }
  return next;
}

/**
 * A multi-turn test's `config` expecting `perTurn`, turn by turn, and nothing for the whole
 * conversation: its own list is removed, so the conversation expects the turns joined.
 */
export function withCallsPerTurnOnly(
  config: Record<string, unknown> | null | undefined,
  perTurn: ExpectedToolCallsPerTurn
): Record<string, unknown> {
  const next = withExpectedToolCalls(config, { perTurn });
  delete next[EXPECTED_TOOL_CALLS_KEY];
  return next;
}

/** The same calls, expecting any arguments. */
export function withoutArguments(
  calls: ExpectedToolCall[]
): ExpectedToolCall[] {
  return calls.map(call => ({ name: call.name }));
}
