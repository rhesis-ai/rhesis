import type {
  Expect,
  Message,
  Simulation,
  TestSpec,
} from '@/utils/api-client/interfaces/test-spec';
import type { MetricTarget } from '@/utils/api-client/interfaces/metric';
import type { TestOutput } from '@/utils/api-client/interfaces/test-results';
import { UUID } from 'crypto';
import { Tag } from './tag';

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
  user_id?: UUID;
  assignee_id?: UUID | null;
  owner_id?: UUID | null;
  parent_id?: UUID;
  topic_id?: UUID;
  requirement_id?: UUID;
  organization_id?: UUID;
  tags?: Tag[];
  test_metadata?: Record<string, unknown>;
  test_parameters?: Record<string, unknown> | null;
  origin?: TestOrigin | null;
  language_code?: string | null;
  /** Project metrics attached to this test, on top of its set's or requirement's. */
  attached_metric_ids?: UUID[];
}

/** A project metric attached to a test, as the test read returns it. */
export interface AttachedMetric {
  id: UUID;
  name: string;
  description?: string | null;
  backend?: string | null;
  score_type?: string | null;
}

export interface TestCreate extends TestBase {
  requirement?: string;
  topic?: string;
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
  attached_metrics?: AttachedMetric[];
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
export interface TestBulkCreate extends Partial<TestSpec> {
  requirement?: string;
  topic?: string;
  origin?: TestOrigin | null;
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

// Test execution interfaces: a stored test by id, or a test's shape inline
export interface TestExecuteRequest extends Partial<TestSpec> {
  test_id?: UUID;
  endpoint_id: UUID;
  evaluate_metrics?: boolean;
  requirement?: string;
  topic?: string;
}

export interface TestExecuteResponse {
  execution_time: number; // Milliseconds
  test_output?: TestOutput;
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
  /** False keeps the messages, earlier ones as history; true drafts a simulation goal. Default true. */
  has_simulation?: boolean;
}

export interface ConversationTestExtractionResponse {
  requirement: string;
  // A topic path
  topic: string;
  messages: Message[];
  simulation: Simulation | null;
  expect: Expect;
}

export interface TestFacets {
  requirements: string[];
  topics: string[];
  /** Which `has_simulation` values the tests in scope have. */
  has_simulation?: boolean[];
  /** Older backends: "scripted" and/or "simulated". */
  facets?: string[];
}

export const EVALUATION_SOURCE_KIND = {
  TEST_SET: 'test_set',
  REQUIREMENT: 'requirement',
  TEST: 'test',
} as const;
export type EvaluationSourceKind =
  (typeof EVALUATION_SOURCE_KIND)[keyof typeof EVALUATION_SOURCE_KIND];

/** Where a metric judging a test comes from. */
export interface EvaluationSource {
  kind: EvaluationSourceKind;
  id?: string | null;
  name?: string | null;
  /** A metric written on the test itself, rather than an attached project metric. */
  own?: boolean;
}

/** A metric that judges a test, as `GET /tests/{id}/evaluation` lists it. */
export interface EvaluationMetric {
  id: string;
  name: string;
  description?: string | null;
  backend?: string | null;
  score_type?: string | null;
  class_name?: string | null;
  requires_ground_truth?: boolean | null;
  target?: MetricTarget | null;
  /** The reference values it reads: `response`, `tool_calls`, `goal`. */
  needs?: string[] | null;
}

export interface TestEvaluationEntry {
  metric: EvaluationMetric;
  sources: EvaluationSource[];
  /** A metric written on the test itself. */
  own?: boolean;
}
