import type { Facet } from '@/utils/api-client/interfaces/test-spec';
import { UUID } from 'crypto';
import { Prompt } from './prompt';
import { Tag } from './tag';
import { TestTypeValue } from '@/constants/test-types';
import type { TestSpec } from './test-spec';

// Where a test came from; null for one written by hand or generated from a prompt
export const TEST_ORIGIN = {
  DOCUMENT: 'document',
  TRACE: 'trace',
  PROBE: 'probe',
  IMPORT: 'import',
} as const;

export type TestOrigin = (typeof TEST_ORIGIN)[keyof typeof TEST_ORIGIN];

// Base interfaces for related entities
export interface UserReference {
  id: UUID;
  name?: string;
  given_name?: string;
  family_name?: string;
  email?: string;
  picture?: string;
}

export interface TypeLookup {
  id: UUID;
  type_value: string;
}

export interface Topic {
  id: UUID;
  name: string;
  levels?: string[];
}

export interface Requirement {
  id: UUID;
  name: string;
}

// Test interfaces
export interface TestBase extends Partial<TestSpec> {
  prompt_id?: UUID;
  test_type_id?: UUID;
  user_id?: UUID;
  assignee_id?: UUID | null;
  owner_id?: UUID | null;
  test_configuration?: Record<string, unknown>;
  parent_id?: UUID;
  topic_id?: UUID;
  requirement_id?: UUID;
  organization_id?: UUID;
  tags?: Tag[];
  test_metadata?: Record<string, unknown>;
  test_parameters?: Record<string, unknown> | null;
  origin?: TestOrigin | null;
  language_code?: string | null;
}

export interface TestCreate extends TestBase {
  requirement?: string;
  topic?: string;
  prompt?: TestPromptCreate;
  test_type?: string;
}

export interface TestUpdate extends Partial<TestBase> {
  // Names resolved server-side; a topic path is created when new
  requirement?: string;
  topic?: string;
}

export interface Test extends TestBase {
  id: UUID;
  created_at: string;
  updated_at: string;
}

export interface TestDetail extends Test {
  prompt?: Prompt;
  test_type?: TypeLookup;
  user?: UserReference;
  assignee?: UserReference;
  owner?: UserReference;
  topic?: Topic;
  requirement?: Requirement;
  counts?: {
    comments?: number;
    tasks?: number;
    files?: number;
  };
}

// Bulk creation interfaces
export interface TestPromptCreate {
  content: string;
  language_code?: string;
  demographic?: string;
  dimension?: string;
  expected_response?: string;
}

export interface TestBulkCreate extends Partial<TestSpec> {
  prompt?: TestPromptCreate; // Optional - only required for single-turn tests
  requirement?: string;
  topic?: string;
  origin?: TestOrigin | null;
  test_configuration?: Record<string, unknown>; // Required for multi-turn tests (must contain 'goal')
  test_parameters?: Record<string, unknown> | null;
  assignee_id?: UUID;
  owner_id?: UUID;
}

export interface TestBulkCreateRequest {
  tests: TestBulkCreate[];
  test_set_id?: UUID;
}

export interface TestBulkCreateResponse {
  success: boolean;
  message: string;
}

// Test execution interfaces
export interface TestExecuteRequest {
  // Option 1: Use existing test
  test_id?: UUID;

  // Required: Endpoint to execute against
  endpoint_id: UUID;

  // Optional: Control metric evaluation
  evaluate_metrics?: boolean;

  // Option 2: Define test inline (required if test_id not provided)
  // For single-turn tests
  prompt?: TestPromptCreate;

  // For multi-turn tests
  test_configuration?: Record<string, unknown>;

  // Required metadata if test_id not provided
  requirement?: string;
  topic?: string;

  // Optional: Explicitly specify test type (otherwise auto-detected)
  test_type?: TestTypeValue;
}

export interface TestExecuteResponse {
  execution_time: number; // Milliseconds
  test_output?: string | Record<string, unknown>; // Always returned
  status: 'Pass' | 'Fail' | 'Error' | 'Pending'; // Status
}

// Conversation-to-test interfaces
export interface ConversationMessage {
  role: string;
  content: string;
}

export interface ConversationToTestRequest {
  messages: ConversationMessage[];
  endpoint_id?: string;
  test_type?: TestTypeValue;
}

export interface ConversationTestExtractionResponse {
  test_type: TestTypeValue;
  requirement: string;
  // A topic path; its first level is the category
  topic: string;
  prompt_content?: string;
  expected_response?: string;
  test_configuration?: Record<string, unknown>;
}

export interface TestFacets {
  requirements: string[];
  topics: string[];
  test_types: string[];
  /** Which facets the tests in scope have. */
  facets: Facet[];
}
