import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { FACET, type TestSpec } from '@/utils/api-client/interfaces/test-spec';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';
import {
  isConversationResult,
  resultAnswer,
  resultAsk,
  resultExpectedResponse,
  resultFacet,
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
      test_output: { output: 'Thirty days' } as TestResultDetail['test_output'],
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
        goal_evaluation: { reason: 'Refund granted' },
      } as TestResultDetail['test_output'],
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

  it('reads a result with no stored spec from its prompt', () => {
    const r = result({
      test: {
        id: 't-1',
        prompt: { id: 'p-1', content: 'Refund?', expected_response: 'Yes' },
      },
    } as unknown as Partial<TestResultDetail>);
    expect(isConversationResult(r)).toBe(false);
    expect(resultAsk(r).text).toBe('Refund?');
    expect(resultExpectedResponse(r)).toBe('Yes');
  });

  it('reads a result with no stored spec but a transcript as a simulation', () => {
    const r = result({
      test_output: {
        conversation_summary: [{ turn: 1 }],
      } as TestResultDetail['test_output'],
    });
    expect(resultFacet(r)).toBe(FACET.SIMULATED);
    expect(isConversationResult(r)).toBe(true);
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
});
