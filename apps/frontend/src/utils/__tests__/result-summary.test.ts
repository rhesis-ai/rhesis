import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { FACET, type TestSpec } from '@/utils/api-client/interfaces/test-spec';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';
import {
  resultAnswer,
  resultAsk,
  resultFacet,
  resultRunsAs,
  resultSentTurns,
} from '@/utils/result-summary';

function result(fields: Partial<TestResultDetail>): TestResultDetail {
  return { id: 'r-1', ...fields } as TestResultDetail;
}

const oneTurn: TestSpec = {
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
  it('reads a stored one-turn spec', () => {
    const r = result({
      test_spec: oneTurn,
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
    expect(resultAsk(r)).toEqual({
      label: SPEC_COPY.USER_SAYS,
      text: 'What is the refund window?',
    });
    expect(resultAnswer(r)).toBe('Thirty days');
  });

  it('reads a simulated spec as asking for its goal', () => {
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
    expect(resultAsk(r)).toEqual({
      label: SPEC_COPY.GOAL,
      text: 'Get a refund',
    });
    expect(resultAnswer(r)).toBe('Refund granted');
  });

  it('reads a result with no stored spec as having no ask', () => {
    const r = result({});
    expect(resultAsk(r).text).toBe('');
  });

  it('reads a result with no stored spec but simulated turns as a simulation', () => {
    const r = result({
      test_output: {
        turns: [{ index: 0, source: 'simulated', input: 'Hi', reply: 'Hey' }],
        stop_reason: 'max_turns',
      },
    });
    expect(resultFacet(r)).toBe(FACET.SIMULATED);
  });

  it('reads one given turn and its follow-up as scripted', () => {
    const r = result({
      test_spec: oneTurn,
      test_output: {
        turns: [
          { index: 0, source: 'given', input: 'Hi', reply: 'Hello' },
          { index: 1, source: 'script', input: 'Refund?', reply: 'Yes' },
        ],
        stop_reason: 'script_ended',
      },
    });
    expect(resultFacet(r)).toBe(FACET.SCRIPTED);
  });

  it('reads no answer from a test that sent nothing', () => {
    const r = result({
      test_spec: oneTurn,
      test_output: {
        turns: [],
        stop_reason: 'error',
        error: { kind: 'not_run', message: 'Not run' },
      },
    });
    expect(resultAnswer(r)).toBe('');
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
    expect(resultRunsAs(result({ test_spec: oneTurn }))).toBe(
      'Scripted, 1 turn'
    );
  });
});
