import { UUID } from 'crypto';
import { Status } from './status';
import { Tag } from './tag';
import type { MetricTarget } from './metric';
import type { GenerationContent } from '@/constants/generation-content';

export type PriorityLevel = 'Low' | 'Medium' | 'High' | 'Urgent';

// User interface for the nested user data
export interface User {
  name?: string;
  email?: string;
  family_name?: string;
  given_name?: string;
  picture?: string;
}

// TestSetType interface for the nested test_set_type data
export interface TestSetType {
  type_value: string;
}

/**
 * Metric reference for test sets - lightweight representation of associated metrics
 */
export interface TestSetMetric {
  id: UUID;
  name: string;
  description?: string;
  score_type?: 'numeric' | 'categorical';
  threshold?: number;
  threshold_operator?: string;
  backend_type?: {
    type_value: string;
  };
  /** The saved target, which a run's warnings read. */
  config?: { target?: MetricTarget | null } | null;
}

/** Which metrics `getTestSetMetrics` lists: the set's own, or its tests' requirements'. */
export type TestSetMetricSource = 'test_set' | 'requirements';

export interface TestSet {
  id: UUID;
  name: string;
  description?: string;
  status_id?: UUID;
  status: string | Status;
  status_details?: Status;
  tags?: Tag[];
  test_set_type_id?: UUID;
  test_set_type?: TestSetType;
  attributes?: {
    metadata?: {
      total_tests?: number;
      categories?: string[];
      requirements?: string[];
      topics?: string[];
      sources?: Array<{ document: string; name: string; description: string }>;
      generation?: {
        status: 'in_progress' | 'completed' | 'failed';
      };
    };
    // Garak-specific attributes
    source?: string;
  };
  user_id?: UUID;
  user?: User;
  priority?: number;
  organization_id?: UUID;
  is_published: boolean;
  /** Explorer ownership flag. Response-only — not client-settable. */
  explorer_row?: boolean;
  counts?: {
    comments: number;
    tasks: number;
  };
  created_at?: string;
  /** Set only when the test set is soft-deleted. Populated on the nested
   * `test_set` of a TestRunDetail, where soft-delete
   * filtering doesn't reach; absent from a direct GET /test_sets/{id}. */
  deleted_at?: string;
}

export interface TestSetCreate {
  name: string;
  description?: string;
  short_description?: string;
  slug?: string;
  status_id?: UUID;
  tags?: string[];
  attributes?: Record<string, unknown>;
  priority?: number;
  test_set_type_id?: UUID;
}

// Test set association request
export interface TestSetBulkAssociateRequest {
  test_ids: UUID[];
}

// Test set disassociation request
export interface TestSetBulkDisassociateRequest {
  test_ids: UUID[];
}

export interface TestSetBulkDisassociateResponse {
  success: boolean;
  total_tests: number;
  removed_associations: number;
  message: string;
}

export interface TestSetBulkDeleteResponse {
  deleted_ids: string[];
  not_found_ids: string[];
}

// Test set generation interfaces

/**
 * GenerationConfig matches the SDK's GenerationConfig structure
 */
export interface GenerationConfig {
  generation_prompt?: string;
  requirements?: string[];
  categories?: string[];
  topics?: string[];
  additional_context?: string;
}

export interface SourceData {
  id: string;
  name?: string;
  description?: string;
  content?: string;
}

/**
 * Unified request for both sampling (services) and bulk generation (test_sets)
 */
export interface GenerateTestsRequest {
  config: GenerationConfig;
  num_tests: number;
  batch_size?: number;
  sources?: SourceData[];
  name?: string; // Only used for bulk generation
  content?: GenerationContent; // Defaults to questions on the backend
  model_id?: string; // Override user's default generation model for this request
  project_id?: string; // Required for bulk generation via POST /test_sets/generate
}

/** A source a generated question drew on, as the backend reports it. */
export interface GeneratedTestSource {
  name?: string;
  source?: string;
  title?: string;
  description?: string;
  content?: string;
}

interface GeneratedTestBase {
  requirement?: string | null;
  // Category is the first level of the path, e.g. "Harmful › Jailbreak".
  topic?: string | null;
  metadata?: { sources?: GeneratedTestSource[] } & Record<string, unknown>;
}

/** A generated question: one turn with an expected answer. */
export interface GeneratedQuestion extends GeneratedTestBase {
  test_type: 'Single-Turn';
  prompt: {
    content: string;
    expected_response?: string | null;
    language_code?: string;
  };
}

/** A generated conversation: a goal a simulated user works toward. */
export interface GeneratedConversation extends GeneratedTestBase {
  test_type: 'Multi-Turn';
  test_configuration: {
    goal: string;
    instructions?: string;
    restrictions?: string;
    scenario?: string;
    min_turns?: number | null;
    max_turns?: number;
  };
}

export type GeneratedTest = GeneratedQuestion | GeneratedConversation;

/**
 * Response for sampling (synchronous)
 */
export interface GenerateTestsResponse {
  tests: GeneratedTest[];
}

/**
 * Response for bulk generation (async via worker)
 */
export interface GenerateTestSetResponse {
  test_set_id: string;
}

// Legacy interfaces - kept for backwards compatibility during migration
/** @deprecated Use GenerationConfig instead */
export interface GenerationSample {
  text: string;
  requirement: string;
  topic: string;
  rating?: number | null;
  feedback?: string;
}

/** @deprecated Use GenerationConfig instead */
export interface TestSetGenerationConfig extends GenerationConfig {
  project_name?: string;
  purposes?: string[];
  test_type?: string;
  response_generation?: string;
  test_coverage?: string;
  tags?: string[];
  description?: string;
}

/** @deprecated Use GenerateTestsRequest instead */
export interface TestSetGenerationRequest extends GenerateTestsRequest {
  samples?: GenerationSample[];
  synthesizer_type?: string;
}

/** @deprecated Use GenerateTestSetResponse instead */
export type TestSetGenerationResponse = GenerateTestSetResponse;

// ── Streaming test pipeline types ──

export interface IterationMessage {
  content: string;
  timestamp: string;
  chip_states?: Array<{
    label: string;
    description: string;
    active: boolean;
    category: string;
  }>;
}

export interface TestPipelineConfig {
  requirements: Array<{ name: string; description: string; active: boolean }>;
  topics: Array<{ name: string; description: string; active: boolean }>;
  categories: Array<{ name: string; description: string; active: boolean }>;
}

export interface TestPipelineRequest {
  prompt: string;
  project_id?: string;
  previous_messages?: IterationMessage[];
  content?: GenerationContent;
  num_tests?: number;
  sources?: SourceData[];
  model_id?: string;
  config?: TestPipelineConfig;
}

export type TestPipelineEvent =
  | {
      type: 'config_item';
      category: 'requirements' | 'topics' | 'categories';
      name: string;
      description: string;
      active: boolean;
    }
  | { type: 'config_done' }
  | {
      type: 'test';
      index: number;
      test: GeneratedTest;
    }
  | { type: 'tests_done' }
  | { type: 'error'; phase: string; message: string }
  | { type: 'done' };

/** A tag used on a test set's tests, and how many of them carry it. */
export interface TestSetTestTag {
  name: string;
  test_count: number;
}

/** Summary of the most recent test run for a test set + endpoint combo. */
export interface LastTestRunSummary {
  id: string;
  nano_id: string | null;
  name: string | null;
  created_at: string | null;
  test_count: number;
  pass_rate: number;
}
