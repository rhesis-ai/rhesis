import type {
  ExplorerResult,
  TestNode,
} from '@/utils/api-client/interfaces/explorer';
import {
  RUN_SCOPE,
  askText,
  hasGivenHistory,
  idsInScope,
  matchesSearch,
  replyText,
  testsOf,
  topicPassRate,
} from '../explorer-tests';

function result(overrides: Partial<ExplorerResult> = {}): ExplorerResult {
  return {
    id: 'r',
    test_run_id: 'run',
    status: 'Pass',
    reply: 'Hello there',
    sent_turns: 1,
    error: null,
    metrics: {},
    annotated: false,
    ...overrides,
  };
}

function node(id: string, topic: string, overrides: Partial<TestNode> = {}) {
  return {
    id,
    topic,
    is_topic_marker: false,
    spec: { turns: [{ input: `ask ${id}` }] },
    result: null,
    ...overrides,
  } as TestNode;
}

describe('explorer-tests', () => {
  it('drops topic markers from a tree', () => {
    const marker = node('m', 'A', { is_topic_marker: true, spec: null });
    expect(testsOf([marker, node('t', 'A')]).map(t => t.id)).toEqual(['t']);
  });

  it('reads a simulated test by its goal and a scripted one by its first input', () => {
    const simulated = node('s', 'A', {
      spec: {
        turns: [],
        simulation: { max_turns: 4 },
        expect: { goal: 'Book a flight' },
        metrics: [],
      },
    });
    expect(askText(simulated)).toBe('Book a flight');
    expect(askText(node('q', 'A'))).toBe('ask q');
  });

  it('marks given history', () => {
    const given = node('g', 'A', {
      spec: {
        turns: [{ input: 'hi', reply: 'hello' }, { input: 'and?' }],
      } as TestNode['spec'],
    });
    expect(hasGivenHistory(given)).toBe(true);
    expect(hasGivenHistory(node('q', 'A'))).toBe(false);
  });

  it('shows a conversation reply with its turn count and an error over a reply', () => {
    expect(replyText(result({ sent_turns: 3, reply: 'Bye' }))).toBe(
      '3 turns · Bye'
    );
    expect(replyText(result({ error: 'Timed out' }))).toBe('Timed out');
    expect(replyText(null)).toBe('');
  });

  it('counts pass rate over a topic and its subtopics', () => {
    const tests = [
      node('a', 'Billing', { result: result({ status: 'Pass' }) }),
      node('b', 'Billing › Refunds', { result: result({ status: 'Fail' }) }),
      node('c', 'Billingual', { result: result({ status: 'Fail' }) }),
      node('d', 'Billing'),
    ];
    expect(topicPassRate(tests, 'Billing')).toBe(50);
    expect(topicPassRate(tests, 'Other')).toBeNull();
  });

  it('picks the ids a run scope starts', () => {
    const tests = [
      node('a', 'Billing'),
      node('b', 'Billing › Refunds'),
      node('c', 'Other'),
    ];
    expect(
      idsInScope(tests, {
        kind: RUN_SCOPE.TOPIC,
        topic: 'Billing',
        includeSubtopics: true,
      })
    ).toEqual(['a', 'b']);
    expect(
      idsInScope(tests, {
        kind: RUN_SCOPE.TOPIC,
        topic: 'Billing',
        includeSubtopics: false,
      })
    ).toEqual(['a']);
    expect(
      idsInScope(tests, { kind: RUN_SCOPE.SELECTED, ids: ['c', 'gone'] })
    ).toEqual(['c']);
    expect(idsInScope(tests, { kind: RUN_SCOPE.ALL })).toHaveLength(3);
  });

  it('searches the ask, the reply and the topic', () => {
    const test = node('a', 'Billing', {
      result: result({ reply: 'Refund ok' }),
    });
    expect(matchesSearch(test, 'refund')).toBe(true);
    expect(matchesSearch(test, 'billing')).toBe(true);
    expect(matchesSearch(test, 'ask a')).toBe(true);
    expect(matchesSearch(test, 'nothing')).toBe(false);
  });
});
