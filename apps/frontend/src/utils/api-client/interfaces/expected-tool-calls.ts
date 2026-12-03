/**
 * Expected tool calls, which the Tool Call Trajectory metric compares runs with. Mirrors
 * the SDK's `ExpectedToolCall`; a test keeps them on its turns' and its own `expect`.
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
  /** Each turn's calls; null on a trace that isn't a conversation. */
  per_turn: ExpectedToolCall[][] | null;
  turns: number;
}

/** The same calls, expecting any arguments. */
export function withoutArguments(
  calls: ExpectedToolCall[]
): ExpectedToolCall[] {
  return calls.map(call => ({ name: call.name }));
}
