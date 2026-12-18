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
import { askOf, facetOf, isGiven } from '@/utils/test-spec';
import { TOPIC_SEPARATOR } from '@/utils/topic-path';

export const RUN_SCOPE = {
  ALL: 'all',
  TOPIC: 'topic',
  SELECTED: 'selected',
} as const;
export type RunScopeKind = (typeof RUN_SCOPE)[keyof typeof RUN_SCOPE];

export type RunScope =
  | { kind: typeof RUN_SCOPE.ALL }
  | { kind: typeof RUN_SCOPE.TOPIC; topic: string; includeSubtopics: boolean }
  | { kind: typeof RUN_SCOPE.SELECTED; ids: string[] };

export const EXPLORER_COPY = {
  REPLY_TURNS: (turns: number, reply: string) => `${turns} turns · ${reply}`,
  TURNS: (turns: number) => `${turns} ${turns === 1 ? 'turn' : 'turns'}`,
  GIVEN_HISTORY: 'Given history',
  NOT_RUN: 'Not run',
  RUNNING: 'Running…',
  RESULT_OF: (status: string) => `Open the ${status} result`,
  ANNOTATED: 'Annotated',
  NO_METRICS: 'No metric judged this result.',
  RUN_QUEUED: (count: number) =>
    `Running ${count} ${count === 1 ? 'test' : 'tests'}.`,
  RUN_FINISHED: 'The run finished. Results are updated.',
  VIEW_RUN: 'View run',
  NOTHING_TO_RUN: 'No tests in this scope.',
  NO_ENDPOINT: 'Choose an endpoint in Explorer settings first.',
  FILES_LEFT_OUT: (count: number) =>
    `left out ${count} attached ${count === 1 ? 'file' : 'files'}`,
  SETTINGS_HINT:
    'Run the tests again to see results with a new endpoint or metric.',
} as const;

/** The tests of a tree, without its topic markers. */
export function testsOf(nodes: TestNode[]): TestNode[] {
  return nodes.filter(node => !node.is_topic_marker && node.spec);
}

/** A node's spec with every field present, so the spec helpers can read it. */
export function fullSpec(node: Pick<TestNode, 'spec'>): TestSpec {
  return {
    turns: node.spec?.turns ?? [],
    simulation: node.spec?.simulation ?? null,
    expect: node.spec?.expect ?? {},
    metrics: node.spec?.metrics ?? [],
  };
}

/** What the test asks: a scripted test's first input, a simulation's goal. */
export function askText(node: Pick<TestNode, 'spec'>): string {
  return askOf(fullSpec(node));
}

export function hasGivenHistory(node: Pick<TestNode, 'spec'>): boolean {
  return fullSpec(node).turns.some(isGiven);
}

export function facetOfNode(node: Pick<TestNode, 'spec'>) {
  return facetOf(fullSpec(node));
}

/** The reply a result ended on, with the turn count for a conversation; its error otherwise. */
export function replyText(result: ExplorerResult | null): string {
  if (!result) return '';
  if (result.error) return result.error;
  const reply = result.reply ?? '';
  return result.sent_turns > 1
    ? EXPLORER_COPY.REPLY_TURNS(result.sent_turns, reply)
    : reply;
}

function isUnder(topic: string, ancestor: string): boolean {
  return topic === ancestor || topic.startsWith(ancestor + TOPIC_SEPARATOR);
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

/** The ids a run of `scope` starts, read from the tree already loaded. */
export function idsInScope(tests: TestNode[], scope: RunScope): string[] {
  if (scope.kind === RUN_SCOPE.SELECTED) {
    const chosen = new Set(scope.ids);
    return tests.filter(test => chosen.has(test.id)).map(test => test.id);
  }
  if (scope.kind === RUN_SCOPE.ALL) return tests.map(test => test.id);
  return tests
    .filter(test =>
      scope.includeSubtopics
        ? isUnder(test.topic, scope.topic)
        : test.topic === scope.topic
    )
    .map(test => test.id);
}

/** Search over what the grid shows: the ask, the reply and the topic. */
export function matchesSearch(test: TestNode, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return [askText(test), replyText(test.result), test.topic].some(text =>
    text.toLowerCase().includes(q)
  );
}
