/**
 * Values of the endpoint report, matching the backend's MappedField, TargetAvailability
 * and EndpointTraceTier enums. Keep in step with apps/backend/src/rhesis/backend/app/constants.py.
 */
export const MAPPED_FIELDS = {
  OUTPUT: 'output',
  TOOL_CALLS: 'tool_calls',
  CONTEXT: 'context',
  METADATA: 'metadata',
  USAGE: 'usage',
  CONVERSATION_ID: 'conversation_id',
} as const;

export type MappedField = (typeof MAPPED_FIELDS)[keyof typeof MAPPED_FIELDS];

export const TARGET_AVAILABILITY = {
  SEEN: 'seen',
  NOT_SEEN: 'not_seen',
  NOT_POSSIBLE: 'not_possible',
} as const;

export type TargetAvailability =
  (typeof TARGET_AVAILABILITY)[keyof typeof TARGET_AVAILABILITY];

export const ENDPOINT_TRACE_TIERS = {
  NONE: 'none',
  INVOCATION: 'invocation',
  REPORTED: 'reported',
  TRACED: 'traced',
  UNKNOWN: 'unknown',
} as const;

export type EndpointTraceTier =
  (typeof ENDPOINT_TRACE_TIERS)[keyof typeof ENDPOINT_TRACE_TIERS];

/** How many days back the endpoint page's report looks. */
export const REPORT_DAYS = 7;
