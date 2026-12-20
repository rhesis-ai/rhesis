/**
 * Shared type definitions for the Test Generation feature
 */

import type { TestSpec } from '@/utils/api-client/interfaces/test-spec';
import type { ConversationTurn } from '@/utils/api-client/interfaces/test-results';

/**
 * Individual chip configuration
 */
export interface ChipConfig {
  id: string;
  label: string;
  description?: string;
  active: boolean;
  colorVariant?: 'blue' | 'purple' | 'orange' | 'green';
}

/**
 * Configuration chips grouped by kind
 */
export interface ConfigChips {
  requirement: ChipConfig[];
  topics: ChipConfig[];
}

/**
 * Chip state for API communication
 */
export interface ChipState {
  label: string;
  description: string;
  active: boolean;
  category: 'requirement' | 'topic' | 'scenario';
}

/** A source a sample drew on. */
export interface SampleContext {
  name: string;
  description?: string;
  content?: string;
}

/**
 * A generated test with rating and feedback. Scripted or simulated, it is the
 * test as it is saved and run: its written turns, and a simulation if it has one.
 */
export interface TestSample {
  id: string;
  spec: Pick<TestSpec, 'turns' | 'simulation' | 'expect'>;
  requirement: string;
  // Full topic path; its first level is the category.
  topic: string;
  rating: number | null; // 1-5 or null
  feedback: string;
  context?: SampleContext[];
  /** The conversation from running the test against the endpoint. */
  conversation?: ConversationTurn[];
  isRunning?: boolean;
  runError?: string;
}

/**
 * Chat message in the refinement interface
 */
export interface ChatMessage {
  id: string;
  type: 'user' | 'assistant' | 'system';
  content: string;
  timestamp: Date;
  chip_states?: ChipState[];
}

/**
 * Current flow step
 */
export type FlowStep = 'input' | 'interface' | 'confirmation';

/**
 * Generation mode
 */
export type GenerationMode = 'ai' | 'template' | 'manual';

/**
 * Template configuration
 */
export interface TestTemplate {
  id: string;
  name: string;
  description: string;
  icon: React.ComponentType<Record<string, unknown>>;
  color: string;
  prompt: string;
  topics: string[];
  popularity?: 'high' | 'medium' | 'low';
}

/**
 * Document processing status
 */
export type DocumentStatus =
  | 'uploading'
  | 'extracting'
  | 'generating'
  | 'completed'
  | 'error';
