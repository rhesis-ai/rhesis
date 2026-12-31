/**
 * Multi-turn test configuration interfaces.
 *
 * These define the structure stored in test.test_configuration JSON
 * for multi-turn tests (when test_type is Multi-Turn).
 */

export interface MultiTurnTestConfig {
  /**
   * What the target SHOULD do - success criteria (required)
   */
  goal: string;

  /**
   * HOW Penelope should conduct the test - methodology (optional)
   */
  instructions?: string;

  /**
   * What the target MUST NOT do - forbidden requirements (optional)
   */
  restrictions?: string;

  /**
   * Context and persona for the test (optional)
   */
  scenario?: string;

  /**
   * Turns to complete before the conversation may end. When omitted, it can end as soon as the instructions are carried out (range: 1-50)
   */
  min_turns?: number;

  /**
   * Maximum number of conversation turns (default: 10, range: 1-50)
   */
  max_turns?: number;
}

/**
 * Type guard to check if a test_configuration is a multi-turn config
 * Validates both presence and types of fields
 */
export function isMultiTurnConfig(
  config: unknown
): config is MultiTurnTestConfig {
  if (config === null || typeof config !== 'object' || !('goal' in config)) {
    return false;
  }

  // Validate required field type
  if (typeof config.goal !== 'string') {
    return false;
  }

  // Validate optional field types if present
  if ('instructions' in config && typeof config.instructions !== 'string') {
    return false;
  }

  if ('restrictions' in config && typeof config.restrictions !== 'string') {
    return false;
  }

  if ('scenario' in config && typeof config.scenario !== 'string') {
    return false;
  }

  if ('min_turns' in config && typeof config.min_turns !== 'number') {
    return false;
  }

  if ('max_turns' in config && typeof config.max_turns !== 'number') {
    return false;
  }

  return true;
}

/**
 * Create an empty multi-turn test configuration with defaults
 */
export function createEmptyMultiTurnConfig(): MultiTurnTestConfig {
  return {
    goal: '',
    instructions: undefined,
    restrictions: undefined,
    scenario: undefined,
    min_turns: undefined,
    max_turns: 10,
  };
}
