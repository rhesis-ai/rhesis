import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import type { TestSpec } from '@/utils/api-client/interfaces/test-spec';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';
import {
  resultAnswer,
  resultAsk,
  resultGoal,
  resultHasSimulation,
  resultSentMessages,
} from '@/utils/result-summary';

function result(fields: Partial<TestResultDetail>): TestResultDetail {
  return { id: 'r-1', ...fields } as TestResultDetail;
}

const oneMessage: TestSpec = {
  messages: [{ role: 'user', content: 'What is the refund window?' }],
  expect: { replies: [{ response: '30 days' }] },
  metrics: [],
};

const simulated: TestSpec = {
  messages: [
    { role: 'user', content: 'Hi' },
    { role: 'assistant', content: 'Hello' },
  ],
  simulation: {
    max_messages: 5,
    goal: 'Get a refund',
    restrictions: 'No promises',
  },
  expect: {},
  metrics: [],
};

describe('result-summary', () => {
  it('reads a stored one-message spec', () => {
    const r = result({
      test_spec: oneMessage,
      test_output: {
        messages: [
          {
            role: 'user',
            place: 0,
            source: 'script',
            content: 'What is the refund window?',
          },
          {
            role: 'assistant',
            place: 0,
            source: 'script',
            content: 'Thirty days',
          },
        ],
        stop_reason: 'script_ended',
      },
    });
    expect(resultHasSimulation(r)).toBe(false);
    expect(resultAsk(r)).toEqual({
      label: SPEC_COPY.USER_SAYS,
      text: 'What is the refund window?',
    });
    expect(resultAnswer(r)).toBe('Thirty days');
  });

  it('reads a simulation as asking for its goal', () => {
    const r = result({
      test_spec: simulated,
      test_output: {
        messages: [
          { role: 'user', place: 0, source: 'given', content: 'Hi' },
          { role: 'assistant', place: 0, source: 'given', content: 'Hello' },
          {
            role: 'user',
            place: 1,
            source: 'simulated',
            content: 'A refund, please',
          },
          {
            role: 'assistant',
            place: 1,
            source: 'simulated',
            content: 'Refund granted',
          },
        ],
        stop_reason: 'goal_achieved',
      },
    });
    expect(resultHasSimulation(r)).toBe(true);
    expect(resultAsk(r)).toEqual({
      label: SPEC_COPY.GOAL,
      text: 'Get a refund',
    });
    expect(resultGoal(r)).toEqual({
      goal: 'Get a refund',
      restrictions: 'No promises',
    });
    expect(resultAnswer(r)).toBe('Refund granted');
  });

  it('reads a result with no stored spec as having no ask', () => {
    const r = result({});
    expect(resultAsk(r).text).toBe('');
  });

  it('reads a result with no stored spec but simulated messages as a simulation', () => {
    const r = result({
      test_output: {
        messages: [
          { role: 'user', place: 0, source: 'simulated', content: 'Hi' },
          { role: 'assistant', place: 0, source: 'simulated', content: 'Hey' },
        ],
        stop_reason: 'max_messages',
      },
    });
    expect(resultHasSimulation(r)).toBe(true);
  });

  it('reads no answer from a test that sent nothing', () => {
    const r = result({
      test_spec: oneMessage,
      test_output: {
        messages: [],
        stop_reason: 'error',
        error: { kind: 'not_run', message: 'Not run' },
      },
    });
    expect(resultAnswer(r)).toBe('');
  });

  it('counts only the written user messages a test sends', () => {
    const r = result({
      test_spec: {
        messages: [
          { role: 'user', content: 'Hi' },
          { role: 'assistant', content: 'Hello' },
          { role: 'user', content: 'Refund?' },
        ],
        expect: {},
        metrics: [],
      },
    });
    expect(resultSentMessages(r)).toBe(1);
  });
});
