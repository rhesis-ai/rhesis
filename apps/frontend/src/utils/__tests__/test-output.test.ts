import {
  lastReply,
  sentMessageCount,
  sentTurnNumbers,
  turnsOfResult,
} from '@/utils/test-output';
import type {
  TestOutput,
  TestResultDetail,
} from '@/utils/api-client/interfaces/test-results';
import outputs from '../../../../../tests/fixtures/test_outputs.json';

describe("a result's stored messages", () => {
  const OUTPUTS = outputs as unknown as Record<string, TestOutput>;
  const result = (output: TestOutput, spec?: TestResultDetail['test_spec']) =>
    ({ test_output: output, test_spec: spec }) as TestResultDetail;

  it('pairs each user message with its reply, numbered from 1', () => {
    const exchanges = turnsOfResult(result(OUTPUTS.given_history_output));
    expect(exchanges.map(t => [t.turn, t.source, t.input, t.reply])).toEqual([
      [
        1,
        'given',
        "I'd like to change my delivery address.",
        "Sure, what's the new one?",
      ],
      [2, 'given', '12 Rue de Rivoli, Paris.', 'Done. Anything else?'],
      [3, 'script', 'Where will my parcel go?', 'To 12 Rue de Rivoli, Paris.'],
    ]);
  });

  it("puts span files and each written reply's expectations on its exchange", () => {
    const file = { id: 'f1', filename: 'receipt.pdf' };
    const exchanges = turnsOfResult(
      result(OUTPUTS.simulated_output, {
        messages: [
          { role: 'user', content: 'My order arrived broken.', files: [] },
        ],
        simulation: { goal: 'Get a refund', max_messages: 5 },
        expect: { replies: [{ response: 'Sorry' }] },
        metrics: [],
      }),
      [[file as never], [], []]
    );
    expect(exchanges.map(t => t.span_files?.length)).toEqual([1, 0, 0]);
    expect(exchanges.map(t => t.expected?.response ?? null)).toEqual([
      'Sorry',
      null,
      null,
    ]);
    expect(exchanges[1].reasoning).toBe(
      'Give the order number to move forward.'
    );
  });

  it('keeps a failed reply and its error', () => {
    const exchanges = turnsOfResult(result(OUTPUTS.failed_reply_output));
    expect(exchanges[1].reply).toBeUndefined();
    expect(exchanges[1].error?.status_code).toBe(500);
  });

  it('has no exchanges for a test that was not run', () => {
    expect(turnsOfResult(result(OUTPUTS.not_run_output))).toEqual([]);
  });

  it('counts only the user messages sent to the endpoint', () => {
    expect(sentMessageCount(OUTPUTS.given_history_output)).toBe(1);
    expect(sentMessageCount(OUTPUTS.simulated_output)).toBe(3);
    expect(sentMessageCount(undefined)).toBe(0);
    expect(
      sentTurnNumbers(turnsOfResult(result(OUTPUTS.given_history_output)))
    ).toEqual([3]);
  });

  it("answers with the endpoint's last reply", () => {
    expect(lastReply(OUTPUTS.simulated_output)).toBe('Refund started.');
    expect(lastReply(OUTPUTS.failed_reply_output)).toBe('Which order?');
    expect(lastReply(OUTPUTS.not_run_output)).toBeUndefined();
  });
});
