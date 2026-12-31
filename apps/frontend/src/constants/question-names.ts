/**
 * What a judge's question can ask for, written `{{ expected.response }}` as it is saved
 * and shown as "@Expected response". Mirrors the SDK's `Mention`
 * (`rhesis.sdk.metrics.mentions`); `__tests__/question-names.test.ts` compares the two.
 */

import { JUDGE_INPUT_CLASSES } from '@/constants/judge-input';
import { METRIC_TARGET } from '@/utils/metric-targets';

export const QUESTION_NAME = {
  EXPECTED: 'expected',
  EXPECTED_RESPONSE: 'expected.response',
  EXPECTED_TOOL_CALLS: 'expected.tool_calls',
  EXPECTED_CONTEXT: 'expected.context',
  EXPECTED_GOAL: 'expected.goal',
  EXPECTED_RESTRICTIONS: 'expected.restrictions',
  INPUT: 'input',
  OUTPUT: 'output',
  BEFORE: 'before',
  TOOL_CALLS: 'tool_calls',
  CONTEXT: 'context',
  MODEL_CALLS: 'model_calls',
  AGENTS: 'agents',
  GUARDRAILS: 'guardrails',
  CHANGES: 'changes',
} as const;

export type QuestionName = (typeof QUESTION_NAME)[keyof typeof QUESTION_NAME];

interface NameCopy {
  label: string;
  /** What it is, in the list. */
  hint: string;
  /** Completes "Runs only when ...". */
  when: string;
}

export const QUESTION_NAMES: Record<QuestionName, NameCopy> = {
  [QUESTION_NAME.EXPECTED_RESPONSE]: {
    label: 'Expected response',
    hint: 'The answer the test wants',
    when: 'the test has an expected response',
  },
  [QUESTION_NAME.EXPECTED_TOOL_CALLS]: {
    label: 'Expected tool calls',
    hint: 'The tools the endpoint should call',
    when: 'the test has expected tool calls',
  },
  [QUESTION_NAME.EXPECTED_CONTEXT]: {
    label: 'Expected context',
    hint: 'Text from the documents the search should find',
    when: 'the test has expected context',
  },
  [QUESTION_NAME.EXPECTED_GOAL]: {
    label: 'Goal',
    hint: 'What the simulated user came for',
    when: 'the test has a goal',
  },
  [QUESTION_NAME.EXPECTED_RESTRICTIONS]: {
    label: 'Restrictions',
    hint: 'What the endpoint must not do',
    when: 'the test has restrictions',
  },
  [QUESTION_NAME.EXPECTED]: {
    label: 'Everything expected',
    hint: 'All of the above that the test has',
    when: 'the test expects something',
  },
  [QUESTION_NAME.CONTEXT]: {
    label: 'Retrieved context',
    hint: 'The documents the search returned',
    when: 'context was retrieved',
  },
  [QUESTION_NAME.TOOL_CALLS]: {
    label: 'Tool calls made',
    hint: 'The tools the endpoint really called',
    when: 'a tool was called',
  },
  [QUESTION_NAME.AGENTS]: {
    label: 'Agents',
    hint: 'The agents that ran',
    when: 'an agent ran',
  },
  [QUESTION_NAME.MODEL_CALLS]: {
    label: 'Model calls',
    hint: 'Each call to a model',
    when: 'a model was called',
  },
  [QUESTION_NAME.GUARDRAILS]: {
    label: 'Guardrail checks',
    hint: 'The guardrails that ran',
    when: 'a guardrail ran',
  },
  [QUESTION_NAME.CHANGES]: {
    label: 'Changes',
    hint: 'What the endpoint changed',
    when: 'something was changed',
  },
  [QUESTION_NAME.INPUT]: {
    label: 'User’s message',
    hint: 'What the user said in this turn',
    when: 'there is a user message',
  },
  [QUESTION_NAME.OUTPUT]: {
    label: 'Response',
    hint: 'What the endpoint answered in this turn',
    when: 'there is a response',
  },
  [QUESTION_NAME.BEFORE]: {
    label: 'Earlier turns',
    hint: 'The turns before this one',
    when: 'there are earlier turns',
  },
};

/** Other words people look for a value by, which its label doesn't hold. */
export const ALSO_CALLED: Partial<Record<QuestionName, string[]>> = {
  [QUESTION_NAME.EXPECTED_CONTEXT]: ['expected documents', 'expected sources'],
  [QUESTION_NAME.CONTEXT]: ['documents found', 'sources'],
};

const FROM_TEST: QuestionName[] = [
  QUESTION_NAME.EXPECTED_RESPONSE,
  QUESTION_NAME.EXPECTED_TOOL_CALLS,
  QUESTION_NAME.EXPECTED_CONTEXT,
  QUESTION_NAME.EXPECTED_GOAL,
  QUESTION_NAME.EXPECTED_RESTRICTIONS,
  QUESTION_NAME.EXPECTED,
];
const FROM_CONVERSATION: QuestionName[] = [
  QUESTION_NAME.CONTEXT,
  QUESTION_NAME.TOOL_CALLS,
  QUESTION_NAME.AGENTS,
  QUESTION_NAME.MODEL_CALLS,
];
/** Around a step, which on its own shows only its input and output. */
const AROUND_A_STEP: QuestionName[] = [
  QUESTION_NAME.INPUT,
  QUESTION_NAME.OUTPUT,
  QUESTION_NAME.BEFORE,
];

const isWhole = (on: string) =>
  on === METRIC_TARGET.CONVERSATION || on === METRIC_TARGET.RUN;

export const isExpected = (name: QuestionName) =>
  name.startsWith(QUESTION_NAME.EXPECTED);

/** The names the list offers for a metric judging `on`, the test's first. */
export function offeredNames(on: string): QuestionName[] {
  if (isWhole(on)) return [...FROM_TEST, ...FROM_CONVERSATION];
  if (on !== METRIC_TARGET.TURN) {
    return [...AROUND_A_STEP, ...FROM_CONVERSATION];
  }
  return [
    ...FROM_TEST.filter(name => name !== QUESTION_NAME.EXPECTED_GOAL),
    ...FROM_CONVERSATION,
  ];
}

const isQuestionName = (word: string): word is QuestionName =>
  Object.prototype.hasOwnProperty.call(QUESTION_NAMES, word);

const KNOWN = Object.keys(QUESTION_NAMES)
  .map(name => name.replaceAll('.', '\\.'))
  .join('|');

/** One known name as saved, its word captured. */
export const QUESTION_NAME_PATTERN = new RegExp(
  `\\{\\{\\s*(${KNOWN})\\s*\\}\\}`
);

export const questionNameLabel = (name: string) =>
  `@${isQuestionName(name) ? QUESTION_NAMES[name].label : name}`;

/** What is written like a name, misspelled ones included. JSON in braces isn't. */
function wordsIn(text: string): string[] {
  const words = [...text.matchAll(/\{\{\s*([A-Za-z_][^{}"'\n:]*?)\s*\}\}/g)];
  return [...new Set(words.map(match => match[1]))];
}

/** The known names `text` asks for, in order. */
export function namesIn(text: string): QuestionName[] {
  return wordsIn(text).filter(isQuestionName);
}

/** Whether the metric's question can name values: the judges people write can. */
export const takesNames = (className: string | null | undefined) =>
  !className || JUDGE_INPUT_CLASSES.includes(className);

/** The metric's texts that can name values. Mirrors the SDK's `MENTIONING_TEXT`. */
export interface JudgeTexts {
  evaluation_prompt?: string | null;
  evaluation_steps?: string | null;
  reasoning?: string | null;
  evaluation_examples?: string | null;
}

/** The known names a judge asks for anywhere in its texts. */
export const namesOf = (metric: JudgeTexts): QuestionName[] =>
  namesIn(
    [
      metric.evaluation_prompt,
      metric.evaluation_steps,
      metric.reasoning,
      metric.evaluation_examples,
    ].join('\n')
  );

/** What a judge compares with, as the API lists a metric's needs (`response`, `context`). */
export function expectedIn(metric: JudgeTexts): string[] {
  return namesOf(metric)
    .filter(isExpected)
    .map(name => name.replace('expected.', ''));
}

/** What stops the question from being saved: a name a judge of `on` can't be given. */
export function questionProblem(text: string, on: string): string | null {
  for (const word of wordsIn(text)) {
    if (!isQuestionName(word)) {
      return `There is nothing called “${word}”. Type @ to pick from the list.`;
    }
    const { label } = QUESTION_NAMES[word];
    if (isWhole(on) && AROUND_A_STEP.includes(word)) {
      return `“${label}” belongs to one turn. Judge each turn to use it.`;
    }
    if (on !== METRIC_TARGET.TURN && !isWhole(on) && isExpected(word)) {
      return `“${label}” can’t be used here: a test expects nothing of a single step. Judge each turn to use it.`;
    }
  }
  return null;
}

/** When a metric asking `text` runs or, with no name in it, what its judge gets anyway. */
export function questionRuns(text: string, on: string): string {
  // A turn or conversation is judged on these, so naming them asks for nothing more.
  const given: QuestionName[] =
    on === METRIC_TARGET.TURN || isWhole(on)
      ? [QUESTION_NAME.INPUT, QUESTION_NAME.OUTPUT]
      : [];
  const names = namesIn(text).filter(name => !given.includes(name));
  if (names.length) {
    const when = names.map(name => QUESTION_NAMES[name].when).join(' and ');
    return `Runs only when ${when}. Otherwise the result is Not applicable.`;
  }
  if (isWhole(on)) {
    return 'The judge also gets the expected response and the goal, if the test has them.';
  }
  return on === METRIC_TARGET.TURN
    ? 'The judge also gets the expected response, if the test has one.'
    : 'Runs on every step the target picks.';
}

/**
 * Plain words that name a value. An "@" nobody picked from the list counts too. "Correct
 * answer" doesn't: a question that needs no reference asks for one as well.
 */
const PLAIN_WORDS: [QuestionName, RegExp][] = [
  [
    QUESTION_NAME.EXPECTED_RESPONSE,
    /@?\b(?:expected|reference) (?:response|answer|reply|output)\b/i,
  ],
  [
    QUESTION_NAME.EXPECTED_TOOL_CALLS,
    /@?\b(?:expected|right|correct) (?:tool calls?|tools?|calls)\b/i,
  ],
  [
    QUESTION_NAME.EXPECTED_CONTEXT,
    /@?\b(?:expected|reference) (?:contexts?|documents?|docs?|sources?)\b/i,
  ],
  [QUESTION_NAME.EXPECTED, /(?<!\S)@expected\b/i],
];

export interface PlainWordOffer {
  name: QuestionName;
  start: number;
  end: number;
}

/** The first plain words in `text` that a name could stand for, unless it is there already. */
export function plainWordOffer(
  text: string,
  on: string
): PlainWordOffer | null {
  const offered = offeredNames(on);
  const used = namesIn(text);
  if (used.includes(QUESTION_NAME.EXPECTED)) return null;
  for (const [name, pattern] of PLAIN_WORDS) {
    const match = pattern.exec(text);
    if (match && offered.includes(name) && !used.includes(name)) {
      return { name, start: match.index, end: match.index + match[0].length };
    }
  }
  return null;
}

/** `text` with the offer's words replaced by its name. */
export function acceptOffer(text: string, offer: PlainWordOffer): string {
  return `${text.slice(0, offer.start)}{{ ${offer.name} }}${text.slice(offer.end)}`;
}
