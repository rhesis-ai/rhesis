/**
 * What a judge reads, kept in its `config.judge_input`. Matches the SDK's `JudgeInput`.
 */
export const JUDGE_INPUT = {
  INPUT_OUTPUT: 'input_output',
  TRACE: 'trace',
} as const;

export type JudgeInputValue = (typeof JUDGE_INPUT)[keyof typeof JUDGE_INPUT];

export const JUDGE_INPUT_KEY = 'judge_input';

/** Judge classes that can read either; the default is the input and output. */
export const JUDGE_INPUT_CLASSES: readonly string[] = [
  'NumericJudge',
  'CategoricalJudge',
];

/** Judge classes that always read the trace. */
export const TRACE_ONLY_CLASSES: readonly string[] = ['TrajectoryJudge'];

export const JUDGE_INPUT_LABELS: Record<JudgeInputValue, string> = {
  [JUDGE_INPUT.INPUT_OUTPUT]: 'The input and output',
  [JUDGE_INPUT.TRACE]: 'The trace',
};

/** What a stored config says the judge reads. */
export function judgeInputOf(
  config: Record<string, unknown> | null | undefined,
  className?: string | null
): JudgeInputValue {
  if (className && TRACE_ONLY_CLASSES.includes(className)) {
    return JUDGE_INPUT.TRACE;
  }
  return config?.[JUDGE_INPUT_KEY] === JUDGE_INPUT.TRACE
    ? JUDGE_INPUT.TRACE
    : JUDGE_INPUT.INPUT_OUTPUT;
}

/** `config` reading `value`. The default is left out, so a judge that never chose sends none. */
export function withJudgeInput<T extends Record<string, unknown>>(
  config: T,
  value: JudgeInputValue
): T {
  const { [JUDGE_INPUT_KEY]: _dropped, ...rest } = config;
  void _dropped;
  return (
    value === JUDGE_INPUT.TRACE ? { ...rest, [JUDGE_INPUT_KEY]: value } : rest
  ) as T;
}
