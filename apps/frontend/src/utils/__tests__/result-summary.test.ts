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

  it('treats an old result with a stored transcript as a simulation', () => {
    const r = result({
      test_output: {
        conversation_summary: [{ turn: 1 }],
      } as unknown as TestResultDetail['test_output'],
    });
    expect(resultFacet(r)).toBe(FACET.SIMULATED);
    expect(isConversationResult(r)).toBe(true);
  });

  it('prefers the run prompt map for an old result', () => {
    const r = result({
      prompt_id: 'p-1' as TestResultDetail['prompt_id'],
      test: {
        prompt: { content: 'Edited later', expected_response: 'Later' },
      } as TestResultDetail['test'],
    });
    const prompts = { 'p-1': { content: 'As run', expected_response: 'Then' } };
    expect(resultAsk(r, prompts).text).toBe('As run');
    expect(resultExpectedResponse(r, prompts)).toBe('Then');
    expect(resultExpectedResponse(r)).toBe('Later');
  });
});
