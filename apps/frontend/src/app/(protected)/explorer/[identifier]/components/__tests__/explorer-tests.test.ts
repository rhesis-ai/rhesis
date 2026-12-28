import type {
  ExplorerResult,
  TestNode,
} from '@/utils/api-client/interfaces/explorer';
import {
  askText,
  hasHistory,
  idsToRun,
  isUnder,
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
    sent_messages: 1,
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
    spec: { messages: [{ role: 'user', content: `ask ${id}` }] },
    result: null,
    ...overrides,
  } as TestNode;
}

describe('explorer-tests', () => {
  it('drops topic markers from a tree', () => {
    const marker = node('m', 'A', { is_topic_marker: true, spec: null });
    expect(testsOf([marker, node('t', 'A')]).map(t => t.id)).toEqual(['t']);
  });

  it('reads a test with a simulation by its goal, else by its first message', () => {
    const simulated = node('s', 'A', {
      spec: {
        messages: [],
        simulation: { goal: 'Book a flight', max_messages: 4 },
        expect: {},
        metrics: [],
      },
    });
    expect(askText(simulated)).toBe('Book a flight');
    expect(askText(node('q', 'A'))).toBe('ask q');
  });

  it('marks history', () => {
    const given = node('g', 'A', {
      spec: {
        messages: [
          { role: 'user', content: 'hi' },
          { role: 'assistant', content: 'hello' },
          { role: 'user', content: 'and?' },
        ],
      } as TestNode['spec'],
    });
    expect(hasHistory(given)).toBe(true);
    expect(hasHistory(node('q', 'A'))).toBe(false);
  });

  it('shows a reply with its message count and an error over a reply', () => {
    expect(replyText(result({ sent_messages: 3, reply: 'Bye' }))).toBe(
      '3 messages · Bye'
    );
    expect(replyText(result({ sent_messages: 1, reply: 'Bye' }))).toBe(
      '1 message · Bye'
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

  it('runs the selected rows, else a topic with its subtopics, else everything', () => {
    const tests = [
      node('a', 'Billing'),
      node('b', 'Billing › Refunds'),
      node('c', 'Other'),
    ];
    expect(idsToRun(tests, ['c', 'gone'], 'Billing')).toEqual(['c']);
    expect(idsToRun(tests, [], 'Billing')).toEqual(['a', 'b']);
    expect(idsToRun(tests, [], null)).toEqual(['a', 'b', 'c']);
  });

  it('reads a topic as under itself and its ancestors only', () => {
    expect(isUnder('Billing', 'Billing')).toBe(true);
    expect(isUnder('Billing › Refunds', 'Billing')).toBe(true);
    expect(isUnder('Billingual', 'Billing')).toBe(false);
    expect(isUnder(null, 'Billing')).toBe(false);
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
