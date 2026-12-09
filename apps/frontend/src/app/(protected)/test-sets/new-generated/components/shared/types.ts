/**
 * Shared type definitions for the Test Generation feature
 */

import type { GenerationContent } from '@/constants/generation-content';
import { ConversationTurn } from '@/utils/api-client/interfaces/test-results';

/**
 * What a generated conversation asks the simulated user to do
 */
export interface ConversationPrompt {
  goal: string;
  instructions: string;
  restrictions: string;
  scenario: string;
}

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
 * Configuration chips grouped by category
 */
export interface ConfigChips {
  requirement: ChipConfig[];
  topics: ChipConfig[];
  category: ChipConfig[];
}

/**
 * Chip state for API communication
 */
export interface ChipState {
  label: string;
  description: string;
  active: boolean;
  category: 'requirement' | 'topic' | 'category' | 'scenario';
}

/** A source a sample drew on. */
export interface SampleContext {
  name: string;
  description?: string;
  content?: string;
}

/**
 * A generated question (one turn) with rating and feedback
 */
export interface QuestionSample {
  id: string;
  content: typeof GenerationContent.QUESTIONS;
  prompt: string;
  response?: string;
  requirement: string;
  // Full topic path; its first level is the category.
  topic: string;
  rating: number | null; // 1-5 or null
  feedback: string;
  isLoadingResponse?: boolean;
  responseError?: string;
  context?: SampleContext[];
}

/**
 * A generated conversation with rating and feedback
 */
export interface ConversationSample {
  id: string;
  content: typeof GenerationContent.CONVERSATIONS;
  prompt: ConversationPrompt;
  response?: string;
  requirement: string;
  topic: string;
  rating: number | null; // 1-5 or null
  feedback: string;
  isLoadingResponse?: boolean;
  responseError?: string;
  context?: SampleContext[];
  // Set once the conversation is simulated against the endpoint
  conversation?: ConversationTurn[];
  conversationError?: string;
  isLoadingConversation?: boolean;
}

/**
 * Union type for all test samples
 */
export type AnyTestSample = QuestionSample | ConversationSample;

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
  category: string[];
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
