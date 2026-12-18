import {
  isSingleReply,
  lastReply,
  sentTurnCount,
  sentTurnNumbers,
  turnsOfResult,
} from '@/utils/test-output';
import type {
  TestOutput,
  TestResultDetail,
} from '@/utils/api-client/interfaces/test-results';
import outputs from '../../../../../tests/fixtures/test_outputs.json';

describe("a result's stored turns", () => {
  const OUTPUTS = outputs as unknown as Record<string, TestOutput>;
  const result = (output: TestOutput, spec?: TestResultDetail['test_spec']) =>
    ({ test_output: output, test_spec: spec }) as TestResultDetail;

  it('numbers turns from 1 and keeps their source and texts', () => {
    const turns = turnsOfResult(result(OUTPUTS.given_history_output));
    expect(turns.map(t => [t.turn, t.source, t.input, t.reply])).toEqual([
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

  it("puts span files and each written turn's expectations on its turn", () => {
    const file = { id: 'f1', filename: 'receipt.pdf' };
    const turns = turnsOfResult(
      result(OUTPUTS.simulated_output, {
        turns: [
          { input: 'My order arrived broken.', expect: { response: 'Sorry' } },
        ],
        simulation: { max_turns: 5 },
        expect: { goal: 'Get a refund' },
        metrics: [],
      }),
      [[file as never], [], []]
    );
    expect(turns.map(t => t.span_files?.length)).toEqual([1, 0, 0]);
    expect(turns.map(t => t.expected?.response ?? null)).toEqual([
      'Sorry',
      null,
      null,
    ]);
    expect(turns[1].reasoning).toBe('Give the order number to move forward.');
  });

  it('keeps a failed turn and its error', () => {
    const turns = turnsOfResult(result(OUTPUTS.failed_turn_output));
    expect(turns[1].reply).toBeUndefined();
    expect(turns[1].error?.status_code).toBe(500);
  });

  it('has no turns for a test that was not run', () => {
    expect(turnsOfResult(result(OUTPUTS.not_run_output))).toEqual([]);
  });

  it('counts only the turns sent to the endpoint', () => {
    expect(sentTurnCount(OUTPUTS.given_history_output)).toBe(1);
    expect(sentTurnCount(OUTPUTS.simulated_output)).toBe(3);
    expect(sentTurnCount(undefined)).toBe(0);
    expect(
      sentTurnNumbers(turnsOfResult(result(OUTPUTS.given_history_output)))
    ).toEqual([3]);
  });

  it('reads one sent turn as a single reply', () => {
    expect(isSingleReply(OUTPUTS.one_turn_output)).toBe(true);
    expect(isSingleReply(OUTPUTS.script_output)).toBe(false);
    expect(isSingleReply(OUTPUTS.not_run_output)).toBe(false);
  });

  it("answers with the last sent turn's reply", () => {
    expect(lastReply(OUTPUTS.simulated_output)).toBe('Refund started.');
    expect(lastReply(OUTPUTS.failed_turn_output)).toBe('Which order?');
    expect(lastReply(OUTPUTS.not_run_output)).toBeUndefined();
  });
});
