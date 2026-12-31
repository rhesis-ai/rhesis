/**
 * The expected values a judge's text can name, saved as `{{ expected.response }}` and shown
 * as "@Expected response". Mirrors the SDK's `Mention` (`rhesis.sdk.metrics.mentions`);
 * `__tests__/question-names.test.ts` compares the two.
 */

import { JUDGE_INPUT_CLASSES } from '@/constants/judge-input';
import { METRIC_TARGET } from '@/constants/metric-target';

export const QUESTION_NAME = {
  RESPONSE: 'expected.response',
  TOOL_CALLS: 'expected.tool_calls',
  GOAL: 'expected.goal',
  RESTRICTIONS: 'expected.restrictions',
} as const;

export type QuestionName = (typeof QUESTION_NAME)[keyof typeof QUESTION_NAME];

interface NameCopy {
  label: string;
  /** What it is, in the list. */
  hint: string;
  /** Completes "Runs only when the test has ...". */
  when: string;
}

export const QUESTION_NAMES: Record<QuestionName, NameCopy> = {
  [QUESTION_NAME.RESPONSE]: {
    label: 'Expected response',
    hint: 'The judge already gets it. Pick it to skip tests without one',
    when: 'an expected response',
  },
  [QUESTION_NAME.TOOL_CALLS]: {
    label: 'Expected tool calls',
    hint: 'The tools the endpoint should call',
    when: 'expected tool calls',
  },
  [QUESTION_NAME.GOAL]: {
    label: 'Goal',
    hint: 'The judge already gets it. Pick it to skip tests without one',
    when: 'a goal',
  },
  [QUESTION_NAME.RESTRICTIONS]: {
    label: 'Restrictions',
    hint: 'What the endpoint must not do in a multi-turn test',
    when: 'restrictions',
  },
};

/**
 * The names the list offers for a metric judging `on`: a goal and restrictions belong to a
 * whole conversation, an expected response to one reply. A single step is held to none.
 */
export function offeredNames(on: string): QuestionName[] {
  const all = Object.values(QUESTION_NAME);
  if (on === METRIC_TARGET.RUN) return all;
  if (on === METRIC_TARGET.TURN) {
    return [QUESTION_NAME.RESPONSE, QUESTION_NAME.TOOL_CALLS];
  }
  if (on === METRIC_TARGET.CONVERSATION) {
    return all.filter(name => name !== QUESTION_NAME.RESPONSE);
  }
  return [];
}

const isQuestionName = (word: string): word is QuestionName =>
  Object.prototype.hasOwnProperty.call(QUESTION_NAMES, word);

/** One known name as saved, its word captured. */
export const QUESTION_NAME_PATTERN = new RegExp(
  `\\{\\{\\s*(${Object.values(QUESTION_NAME)
    .map(name => name.replaceAll('.', '\\.'))
    .join('|')})\\s*\\}\\}`
);

export const questionNameLabel = (name: string) =>
  `@${isQuestionName(name) ? QUESTION_NAMES[name].label : name}`;

/** Every `{{ expected... }}` in `text`, misspelled ones included. */
function wordsIn(text: string): string[] {
  const words = [...text.matchAll(/\{\{\s*(expected(?:\.\w+)*)\s*\}\}/g)];
  return [...new Set(words.map(match => match[1]))];
}

/** The known names in `text`, in order. */
export function namesIn(text: string): QuestionName[] {
  return wordsIn(text).filter(isQuestionName);
}

/** The metric's texts that can name values. Mirrors the SDK's `MENTIONING_TEXT`. */
export interface JudgeTexts {
  evaluation_prompt?: string | null;
  evaluation_steps?: string | null;
  reasoning?: string | null;
  evaluation_examples?: string | null;
}

/** Whether the metric only judges tests with an expected response. */
export function needsExpectedResponse(
  metric: JudgeTexts & {
    class_name?: string | null;
    ground_truth_required?: boolean | null;
  }
): boolean {
  if (metric.ground_truth_required) return true;
  // The braces of other metrics are text.
  if (metric.class_name && !JUDGE_INPUT_CLASSES.includes(metric.class_name)) {
    return false;
  }
  return namesIn(
    [
      metric.evaluation_prompt,
      metric.evaluation_steps,
      metric.reasoning,
      metric.evaluation_examples,
    ].join('\n')
  ).includes(QUESTION_NAME.RESPONSE);
}

/** What stops the text from being saved: a name a judge of `on` can't be given. */
export function questionProblem(text: string, on: string): string | null {
  for (const word of wordsIn(text)) {
    if (!isQuestionName(word)) {
      return `A test has no “${word}”. Type @ to pick from the list.`;
    }
    const { label } = QUESTION_NAMES[word];
    if (word === QUESTION_NAME.RESPONSE && on === METRIC_TARGET.CONVERSATION) {
      return `“${label}” can’t be used here: a multi-turn test has none. Judge each turn to use it.`;
    }
    const wholeTest =
      word === QUESTION_NAME.RESPONSE || word === QUESTION_NAME.TOOL_CALLS;
    if (wholeTest && offeredNames(on).length === 0) {
      return `“${label}” can’t be used here: a test expects nothing of a single step. Judge each turn to use it.`;
    }
  }
  return null;
}

/** What a judge of `on` gets from the test without naming it; null for a single step. */
export function alreadyGiven(on: string): string | null {
  if (on === METRIC_TARGET.TURN) {
    return 'The judge already gets the expected response, if the test has one.';
  }
  if (on === METRIC_TARGET.CONVERSATION) {
    return 'The judge already gets the goal of the test.';
  }
  return on === METRIC_TARGET.RUN
    ? 'The judge already gets the expected response or the goal, if the test has one.'
    : null;
}

/** When a metric with `text` runs; null when it names nothing, so it runs on every test. */
export function questionRuns(text: string): string | null {
  const names = namesIn(text);
  if (!names.length) return null;
  const when = names.map(name => QUESTION_NAMES[name].when).join(' and ');
  return `Runs only when the test has ${when}. Otherwise the result is Not applicable.`;
}
