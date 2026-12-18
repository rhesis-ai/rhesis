import type {
  EndpointAuthType,
  TokenEndpointAuthMethod,
} from '@/constants/endpoint-auth';
import type {
  EndpointTraceTier,
  MappedField,
  TargetAvailability,
} from '@/constants/endpoint-report';
import { Status } from './status';

/** Known fields in endpoint_metadata - extensible via index signature */
export interface EndpointMetadata {
  sdk_connection?: {
    function_name?: string;
    /** The SDK version the connected app registered with. */
    sdk_version?: string;
    [key: string]: unknown;
  };
  function_schema?: {
    description?: string;
    parameters?: Record<string, unknown>;
    [key: string]: unknown;
  };
  mapping_info?: {
    source?: string;
    confidence?: number;
    reasoning?: string;
    [key: string]: unknown;
  };
  validation_error?: {
    error?: string;
    reason?: string;
    [key: string]: unknown;
  };
  last_error?: string;
  created_at?: string;
  last_registered?: string;
  timeout_seconds?: number | null;
  [key: string]: unknown;
}

export type { EndpointTraceTier, MappedField, TargetAvailability };

/** What an endpoint can report, worked out by the backend from its settings. */
export interface EndpointCapabilities {
  tracing: boolean;
  trace_context: boolean;
  connection_type: string;
  mapped: MappedField[];
  multi_turn: boolean;
  /** The request mapping sends `{{ messages }}`, so given turns reach the endpoint. */
  takes_history: boolean;
}

export interface EndpointReportKind {
  kind: string;
  target?: string | null;
  spans: number;
  traces: number;
  reported_share: number;
  timed_share: number;
  token_share?: number | null;
  cost_share?: number | null;
  names: { name: string; count: number }[];
}

export interface EndpointReportTarget {
  on: string;
  availability: TargetAvailability;
  traces: number;
  hint?: string | null;
}

/** `GET /endpoints/{id}/report`: what the endpoint's newest traces hold. */
export interface EndpointReport {
  endpoint_id: string;
  since: string;
  traces: number;
  partial: boolean;
  tier: EndpointTraceTier;
  kinds: EndpointReportKind[];
  fields: {
    duration: boolean;
    status: boolean;
    tokens: boolean;
    cost: boolean;
  };
  reported_keys: string[];
  targets: EndpointReportTarget[];
}

export interface Endpoint {
  id: string;
  name: string;
  description?: string;
  connection_type: 'REST' | 'WebSocket' | 'GRPC' | 'SDK';
  url?: string;
  /** `local-<checkout id>`: an SDK endpoint registered from one checkout of a repo. */
  environment:
    | 'development'
    | 'staging'
    | 'production'
    | 'local'
    | `local-${string}`;

  // Configuration Source
  config_source: 'manual' | 'openapi' | 'llm_generated' | 'sdk';
  endpoint_metadata?: EndpointMetadata;

  // Request Structure
  method?: string;
  endpoint_path?: string;
  request_headers?: Record<string, string>;
  request_mapping?: Record<string, unknown>;

  // Response Handling
  response_format: 'json' | 'xml' | 'text';
  response_mapping?: Record<string, unknown>;

  // Client-declared version of the system behind this endpoint. `null` clears it on update,
  // so the type must admit null for EndpointEditData (Partial<Endpoint>) to accept it.
  version_info?: Record<string, unknown> | null;

  // Tracing control
  disable_tracing?: boolean;

  // What the endpoint can report, from its settings.
  capabilities: EndpointCapabilities;

  // The rhesis-sdk version an SDK endpoint's app must update to; unset when it is current.
  sdk_update_to?: string | null;

  // Invocation timeout in seconds (null/undefined = system default per connection type)
  timeout_seconds?: number | null;

  project_id?: string;
  organization_id?: string;

  created_at?: string;

  // Nested project object (when included in response)
  project?: {
    id?: string;
    name?: string;
  };

  // Nested status object (when included in response)
  status?: Status;

  // Nested user object (when included in the detail response)
  user?: {
    name?: string;
  };

  auth_type?: EndpointAuthType | null;
  has_auth_token?: boolean;
  has_client_secret?: boolean;
  // Client-credentials fields. null clears them on update.
  token_url?: string | null;
  token_endpoint_auth_method?: TokenEndpointAuthMethod | null;
  client_id?: string | null;
  audience?: string | null;
  scopes?: string[] | null;
  extra_payload?: Record<string, unknown> | null;

  // Note: auth_token, client_secret, last_token are write-only fields
  // They can be set during create/update but are never returned in responses
}

// Type for editing endpoints - includes write-only fields.
// id/nano_id are assigned by the backend and ignored in request bodies, so they are
// omitted here to stop callers from spreading a fetched entity straight into an update.
export interface EndpointEditData extends Omit<
  Partial<Endpoint>,
  'id' | 'nano_id'
> {
  // null clears the stored token; undefined leaves it untouched
  auth_token?: string | null;
  client_secret?: string | null;
}

// Type for auto-configure request
export interface AutoConfigureRequest {
  input_text: string;
  url?: string;
  auth_token?: string;
  method?: string;
  probe?: boolean;
}

// Type for auto-configure result
export interface AutoConfigureResult {
  status: 'success' | 'partial' | 'failed';
  request_mapping?: Record<string, unknown>;
  response_mapping?: Record<string, unknown>;
  request_headers?: Record<string, string>;
  url?: string;
  method: string;
  confidence: number;
  reasoning: string;
  warnings: string[];
  probe_response?: Record<string, unknown>;
  probe_success: boolean;
  probe_error?: string;
}

// Type for testing endpoints without saving to database
export interface EndpointTestRequest {
  connection_type: 'REST' | 'WebSocket' | 'GRPC' | 'SDK';
  url: string;
  method: string;
  request_headers: Record<string, string>;
  request_mapping: Record<string, unknown>;
  response_mapping: Record<string, string>;
  auth_type: EndpointAuthType;
  auth_token?: string;
  client_id?: string;
  client_secret?: string;
  token_url?: string;
  token_endpoint_auth_method?: TokenEndpointAuthMethod;
  scopes?: string[];
  audience?: string;
  extra_payload?: Record<string, string>;
  input_data: Record<string, unknown>;
  endpoint_path?: string;
  query_params?: Record<string, unknown>;
  response_format?: 'json' | 'xml' | 'text';
  timeout_seconds?: number;
}

export interface EndpointBulkDeleteResponse {
  deleted_ids: string[];
  not_found_ids: string[];
}

/** Mirrors the backend `EndpointSetupStatus`. `null` when no project is active. */
export interface EndpointSetupStatus {
  configured: boolean | null;
}
