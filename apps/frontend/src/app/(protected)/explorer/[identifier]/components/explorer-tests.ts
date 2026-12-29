/**
 * How Explorer reads its tests: each node is a whole test and its latest result.
 */

import type {
  ExplorerResult,
  TestNode,
} from '@/utils/api-client/interfaces/explorer';
import type { TestSpec } from '@/utils/api-client/interfaces/test-spec';
import { TEST_RESULT_STATUS_NAMES } from '@/utils/test-result-status';
import { passRate } from '@/constants/outcomes';
import { askOf, historyPlaces } from '@/utils/test-spec';
import { TOPIC_SEPARATOR } from '@/utils/topic-path';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';

export const EXPLORER_COPY = {
  REPLY_MESSAGES: (messages: number, reply: string) =>
    `${SPEC_COPY.MESSAGE_COUNT(messages)} · ${reply}`,
  HISTORY: 'History',
  NOT_RUN: 'Not run',
  RUNNING: 'Running…',
  RESULT_OF: (status: string) => `Open the ${status} result`,
  ANNOTATED: 'Annotated',
  NO_METRICS: 'No metric judged this result.',
  RUN_QUEUED: (count: number) =>
    `Running ${count} ${count === 1 ? 'test' : 'tests'}.`,
  RUN_FINISHED: 'The run finished. Results are updated.',
  VIEW_RUN: 'View run',
  NOTHING_TO_RUN: 'No tests to run.',
  NO_ENDPOINT: 'Choose an endpoint in Explorer settings first.',
  FILES_LEFT_OUT: (count: number) =>
    `left out ${count} attached ${count === 1 ? 'file' : 'files'}`,
  SETTINGS_HINT:
    'Run the tests again to see results with a new endpoint or metric.',
  RUN: 'Run',
  RUN_FAILED: 'Failed to start the run.',
  ADD_TEST: 'Add test',
  ADD_TEST_TITLE: 'Add Test',
  /** The inline box's button, named apart from the one that opens the dialog. */
  ADD_THIS_TEST: 'Add this test',
  TEST_INPUT: 'Test input',
  ADD_FAILED: 'Failed to add the test.',
  SUGGEST: 'Suggest tests',
  SEARCH: 'Search tests…',
  INLINE_ADD: 'Type test input and press Enter',
  TOPIC_OPTIONAL: 'Topic (optional)',
  NO_TOPIC: 'No topic',
  FIRST_MESSAGE: 'The first message the test sends',
  ADD_TEST_HINT:
    'The test runs once it is added. Open it from the grid to add more messages, history or a simulation.',
  CANCEL: 'Cancel',
  CREATE: 'Create',
} as const;

/** The tests of a tree, without its topic markers. */
export function testsOf(nodes: TestNode[]): TestNode[] {
  return nodes.filter(node => !node.is_topic_marker);
}

/** A node's spec with every field present, so the spec helpers can read it. */
export function fullSpec(node: Pick<TestNode, 'spec'>): TestSpec {
  return {
    messages: node.spec?.messages ?? [],
    simulation: node.spec?.simulation ?? null,
    expect: node.spec?.expect ?? {},
    metrics: node.spec?.metrics ?? [],
  };
}

/** What the test asks: its first user message, or a simulation's goal. */
export function askText(node: Pick<TestNode, 'spec'>): string {
  return askOf(fullSpec(node));
}

export function hasHistory(node: Pick<TestNode, 'spec'>): boolean {
  return historyPlaces(fullSpec(node)).length > 0;
}

/** The reply a result or a play ended on, with how many messages were sent; its error otherwise. */
export function replyText(
  result: Pick<ExplorerResult, 'reply' | 'sent_messages' | 'error'> | null
): string {
  if (!result) return '';
  if (result.error) return result.error;
  const reply = result.reply ?? '';
  return result.sent_messages > 0
    ? EXPLORER_COPY.REPLY_MESSAGES(result.sent_messages, reply)
    : reply;
}

/** The topic is `ancestor` or one of its subtopics. */
export function isUnder(
  topic: string | null | undefined,
  ancestor: string
): boolean {
  return topic === ancestor || !!topic?.startsWith(ancestor + TOPIC_SEPARATOR);
}

/** The pass rate (0-100) of the tests under a topic, or null when none has a verdict. */
export function topicPassRate(tests: TestNode[], topic: string): number | null {
  let passed = 0;
  let failed = 0;
  for (const test of tests) {
    if (!isUnder(test.topic, topic)) continue;
    const status = test.result?.status;
    if (status === TEST_RESULT_STATUS_NAMES.PASSED) passed += 1;
    if (status === TEST_RESULT_STATUS_NAMES.FAILED) failed += 1;
  }
  return passRate(passed, failed);
}

/** What Run starts: the selected rows, else the tests under `topic`, else all of them. */
export function idsToRun(
  tests: TestNode[],
  selectedIds: string[],
  topic: string | null
): string[] {
  const chosen = new Set(selectedIds);
  const picked =
    chosen.size > 0
      ? tests.filter(test => chosen.has(test.id))
      : tests.filter(test => topic === null || isUnder(test.topic, topic));
  return picked.map(test => test.id);
}

/** Search over what the grid shows: the ask, the reply and the topic. */
export function matchesSearch(test: TestNode, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return [askText(test), replyText(test.result), test.topic].some(text =>
    text.toLowerCase().includes(q)
  );
}
