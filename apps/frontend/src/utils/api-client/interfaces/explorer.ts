/**
 * Interfaces for Explorer (test tree) API.
 * Matches the backend schemas in apps/backend/src/rhesis/backend/app/schemas/explorer.py
 */

import { Status } from './status';
import type { MetricResult, TestOutput } from './test-results';
import type { TestSpec } from './test-spec';
import { UserReference } from './tests';

// =============================================================================
// Explorer test set (TestSet JSON from GET /explorer)
// =============================================================================

/** Bare schemas.TestSet -- what create, detail, import and export return. */
export interface ExplorerTestSet {
  id: string;
  name: string;
  description?: string;
  created_at?: string;
}

/** schemas.TestSetDetail -- only GET /explorer/ expands these relations. */
export interface ExplorerTestSetDetail extends ExplorerTestSet {
  user?: UserReference;
  status?: Status;
}

/** Response from POST /explorer/import/{source_test_set_id} */
export interface ImportExplorerTestSetResponse {
  test_set: ExplorerTestSet;
  imported: number;
  skipped: number;
  /** Files on copied turns, left behind: they belong to the source test. */
  skipped_files: number;
}

/** Response from POST /explorer/export/{source_test_set_id} */
export interface ExportExplorerTestSetResponse {
  test_set: ExplorerTestSet;
  exported: number;
  skipped: number;
  /** Files on copied turns, left behind: they belong to the source test. */
  skipped_files: number;
}

// =============================================================================
// Test Node Interfaces
// =============================================================================

/** A test's latest result, from whichever run or re-score judged it last. */
export interface ExplorerResult {
  id: string;
  test_run_id: string | null;
  /** The result's status name (Pass, Fail, Error), a person's override included. */
  status: string;
  reply: string | null;
  /** How many turns were sent; more than one reads as a conversation. */
  sent_turns: number;
  error: string | null;
  /** Keyed by metric name, as a test result's `test_metrics.metrics`. */
  metrics: Record<string, MetricResult>;
  /** Someone annotated the result. */
  annotated: boolean;
}

export interface TestNode {
  id: string;
  topic: string;
  is_topic_marker: boolean;
  /** The test's shape; null for a topic marker. */
  spec: TestSpec | null;
  result: ExplorerResult | null;
}

/** POST /explorer/{id}/tests: the test's shape, under a topic. */
export type TestNodeCreate = Partial<TestSpec> & { topic?: string };

/** PUT /explorer/{id}/tests/{test_id} moves a test; the test page edits it. */
export interface TestNodeUpdate {
  topic?: string;
}

// =============================================================================
// Topic Interfaces
// =============================================================================

export interface Topic {
  path: string;
  name: string;
  parent_path: string | null;
  depth: number;
  display_name: string;
  display_path: string;
  has_direct_tests: boolean;
  has_subtopics: boolean;
}

export interface TopicCreate {
  path: string;
  labeler?: string;
}

export interface TopicUpdate {
  new_name?: string;
  new_path?: string;
}

// =============================================================================
// Suggestion pipeline (single stream)
// =============================================================================

export interface SuggestionPipelineRequest {
  endpoint_id: string;
  topic?: string | null;
  generate_embeddings?: boolean;
  num_examples?: number;
  num_suggestions?: number;
  user_feedback?: string | null;
}

/** Streamed: one generated test, on the session's topic. */
export interface PipelineSuggestionEvent {
  type: 'suggestion';
  index: number;
  topic: string;
  spec: Partial<TestSpec>;
}

/** Streamed: embedding completed for a single suggestion (index only, no vector). */
export interface PipelineEmbeddingEvent {
  type: 'embedding';
  index: number;
}

/** Streamed: the suggestion played once on the endpoint and judged. Nothing is stored. */
export interface PipelinePlayEvent {
  type: 'play';
  index: number;
  output: TestOutput | null;
  status: string | null;
  metrics: Record<string, MetricResult>;
  error: string | null;
}

/** Streamed: all suggestions (and embeddings) are done. */
export interface PipelineSuggestionsDoneEvent {
  type: 'suggestions_done';
  total: number;
  num_examples_used: number;
  diversity_order: number[] | null;
  /** Diversity metric per row in sorted display order (same length as diversity_order). */
  diversity_scores?: (number | null)[] | null;
}

export interface PipelineSummaryEvent {
  type: 'summary';
  played: number;
  judged: number;
  total: number;
}

export interface PipelineDoneEvent {
  type: 'done';
}

/** A failure of the pipeline itself (e.g. quota), not of one suggestion's play. */
export interface PipelineErrorEvent {
  type: 'error';
  message: string;
}

export type SuggestionPipelineEvent =
  | PipelineSuggestionEvent
  | PipelineEmbeddingEvent
  | PipelinePlayEvent
  | PipelineSuggestionsDoneEvent
  | PipelineSummaryEvent
  | PipelineErrorEvent
  | PipelineDoneEvent;

// =============================================================================
// Explorer settings (stored server-side under adaptive_settings)
// =============================================================================

export interface ExplorerSettingsMetric {
  id: string;
  name: string;
}

export interface ExplorerSettingsEndpoint {
  id: string;
  name: string;
}

export interface ExplorerSettings {
  default_endpoint: ExplorerSettingsEndpoint | null;
  metrics: ExplorerSettingsMetric[];
}

export interface ExplorerSettingsUpdateRequest {
  default_endpoint_id?: string | null;
  metric_ids?: string[] | null;
}
