import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { FACET, type TestSpec } from '@/utils/api-client/interfaces/test-spec';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';
import {
  isConversationResult,
  resultAnswer,
  resultAsk,
  resultExpectedResponse,
  resultFacet,
  resultRunsAs,
  resultSentTurns,
} from '@/utils/result-summary';

function result(fields: Partial<TestResultDetail>): TestResultDetail {
  return { id: 'r-1', ...fields } as TestResultDetail;
}

const exchange: TestSpec = {
  turns: [
    { input: 'What is the refund window?', expect: { response: '30 days' } },
  ],
  expect: {},
  metrics: [],
};

const simulated: TestSpec = {
  turns: [{ input: 'Hi', reply: 'Hello' }],
  simulation: { max_turns: 5 },
  expect: { goal: 'Get a refund' },
  metrics: [],
};

describe('result-summary', () => {
  it('reads a stored spec as one exchange', () => {
    const r = result({
      test_spec: exchange,
      test_output: {
        turns: [
          {
            index: 0,
            source: 'script',
            input: 'What is the refund window?',
            reply: 'Thirty days',
          },
        ],
        stop_reason: 'script_ended',
      },
    });
    expect(resultFacet(r)).toBe(FACET.SCRIPTED);
    expect(isConversationResult(r)).toBe(false);
    expect(resultAsk(r)).toEqual({
      label: SPEC_COPY.USER_SAYS,
      text: 'What is the refund window?',
    });
    expect(resultExpectedResponse(r)).toBe('30 days');
    expect(resultAnswer(r)).toBe('Thirty days');
  });

  it('reads a simulated spec as a conversation asking for its goal', () => {
    const r = result({
      test_spec: simulated,
      test_output: {
        turns: [
          { index: 0, source: 'given', input: 'Hi', reply: 'Hello' },
          {
            index: 1,
            source: 'simulated',
            input: 'A refund, please',
            reply: 'Refund granted',
          },
        ],
        stop_reason: 'goal_achieved',
      },
    });
    expect(resultFacet(r)).toBe(FACET.SIMULATED);
    expect(isConversationResult(r)).toBe(true);
    expect(resultAsk(r)).toEqual({
      label: SPEC_COPY.GOAL,
      text: 'Get a refund',
    });
    expect(resultExpectedResponse(r)).toBeUndefined();
    expect(resultAnswer(r)).toBe('Refund granted');
  });

  it('reads a result with no stored spec as having no ask', () => {
    const r = result({});
    expect(resultAsk(r).text).toBe('');
    expect(resultExpectedResponse(r)).toBeUndefined();
  });

  it('reads a result with no stored spec but simulated turns as a simulation', () => {
    const r = result({
      test_output: {
        turns: [{ index: 0, source: 'simulated', input: 'Hi', reply: 'Hey' }],
        stop_reason: 'max_turns',
      },
    });
    expect(resultFacet(r)).toBe(FACET.SIMULATED);
    expect(isConversationResult(r)).toBe(true);
  });

  it('reads one given turn and its follow-up as a conversation', () => {
    const r = result({
      test_spec: exchange,
      test_output: {
        turns: [
          { index: 0, source: 'given', input: 'Hi', reply: 'Hello' },
          { index: 1, source: 'script', input: 'Refund?', reply: 'Yes' },
        ],
        stop_reason: 'script_ended',
      },
    });
    expect(isConversationResult(r)).toBe(true);
    expect(resultFacet(r)).toBe(FACET.SCRIPTED);
  });

  it('reads a test that sent nothing from its spec', () => {
    const r = result({
      test_spec: exchange,
      test_output: {
        turns: [],
        stop_reason: 'error',
        error: { kind: 'not_run', message: 'Not run' },
      },
    });
    expect(isConversationResult(r)).toBe(false);
    expect(resultAnswer(r)).toBe('');
  });

  it('expects the reply of the last written turn, not a given one', () => {
    const r = result({
      test_spec: {
        turns: [
          { input: 'Hi', expect: { response: 'Hello' } },
          { input: 'Refund?', expect: { response: 'Yes' } },
          { input: 'Thanks', reply: 'Welcome' },
        ],
        expect: {},
        metrics: [],
      },
    });
    expect(resultExpectedResponse(r)).toBe('Yes');
  });

  it('counts only the written turns a test sends', () => {
    const r = result({
      test_spec: {
        turns: [
          { input: 'Hi', reply: 'Hello' },
          { input: 'Refund?' },
          { input: 'Thanks' },
        ],
        expect: {},
        metrics: [],
      },
    });
    expect(resultSentTurns(r)).toBe(2);
    expect(resultRunsAs(r)).toBe('Scripted, 2 turns');
  });

  it('words how a test runs as the test page does', () => {
    expect(resultRunsAs(result({ test_spec: simulated }))).toBe('Simulated');
    expect(
      resultRunsAs(
        result({ test_spec: { ...simulated, turns: [{ input: 'Hi' }] } })
      )
    ).toBe('Simulated, 1 turn');
    expect(resultRunsAs(result({ test_spec: exchange }))).toBe(
      'Scripted, 1 turn'
    );
  });
});
