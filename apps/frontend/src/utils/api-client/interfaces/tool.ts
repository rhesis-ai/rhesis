import { UUID } from 'crypto';
import type { ToolAuthKind } from './tool-provider';

export interface TypeLookup {
  id: UUID;
  type_value: string;
}

/** Known fields in tool_metadata - extensible via index signature */
export interface ToolMetadata {
  repository?: {
    full_name?: string;
    owner?: string;
    repo?: string;
    [key: string]: unknown;
  };
  project?:
    | {
        namespace?: string;
        [key: string]: unknown;
      }
    | string;
  space_key?: string;
  workspace_gid?: string;
  [key: string]: unknown;
}

export interface Tool {
  id: UUID;
  name: string;
  description?: string;
  tool_metadata?: ToolMetadata;
  auth_kind?: ToolAuthKind;
  /** The user approved reading only, so writing needs another approval. */
  needs_write_approval?: boolean;

  // Relationships
  tool_provider_type?: TypeLookup;
}

export interface ToolCreate {
  name: string;
  description?: string;
  tool_provider_type_id: UUID;
  status_id?: UUID;
  credentials: Record<string, unknown>;
  tool_metadata?: ToolMetadata;
  organization_id?: UUID;
  user_id?: UUID;
}

/** A tool to create once the user has approved it at the provider. */
export interface ToolConnectRequest {
  name: string;
  description?: string;
  tool_provider_type_id: UUID;
}

/** The provider's approval page. */
export interface ToolConnectStart {
  authorize_url: string;
}

/** What the provider added to the address when it sent the browser back. */
export interface ToolConnectFinish {
  state: string;
  code: string;
  iss?: string;
}

/** Where a tool can create issues, and what the provider calls such a place. */
export interface IssueDestinations {
  label: string;
  destinations: { id: string; name: string }[];
}

export interface CreateIssueRequest {
  task_id: string;
  destination_id?: string;
}

export interface CreatedIssue {
  issue_key: string;
  issue_url: string;
}

export interface ToolUpdate {
  name?: string;
  description?: string;
  tool_provider_type_id?: UUID;
  status_id?: UUID;
  credentials?: Record<string, unknown>;
  tool_metadata?: ToolMetadata;
  organization_id?: UUID;
  user_id?: UUID;
}

export interface ToolsQueryParams {
  skip?: number;
  limit?: number;
  sort_by?: string;
  sort_order?: 'asc' | 'desc';
  $filter?: string;
}
