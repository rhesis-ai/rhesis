/**
 * Expected tool calls, which the Tool Call Trajectory metric compares runs with. Mirrors
 * the SDK's `ExpectedToolCall`; a test keeps them in `expect`, for the whole test and per reply.
 */

export interface ExpectedToolCall {
  name: string;
  /** Only the keys that matter. Null or missing means any arguments. */
  arguments?: Record<string, unknown> | null;
}

/** GET /telemetry/traces/{trace_id}/tool_calls */
export interface TraceToolCalls {
  /** The whole run's calls. */
  tool_calls: ExpectedToolCall[];
  /** Each turn's calls. */
  per_turn: ExpectedToolCall[][];
  turns: number;
}

/** The same calls, expecting any arguments. */
export function withoutArguments(
  calls: ExpectedToolCall[]
): ExpectedToolCall[] {
  return calls.map(call => ({ name: call.name }));
}
