import {
  DEFAULT_EXECUTION_MODE,
  EXECUTION_MODE,
  executionModeLabel,
} from '@/constants/test-runs';

describe('executionModeLabel', () => {
  it('names a mode the run recorded', () => {
    expect(executionModeLabel(EXECUTION_MODE.SEQUENTIAL)).toBe('Sequential');
    expect(executionModeLabel(EXECUTION_MODE.PARALLEL)).toBe('Parallel');
  });

  it('names the default for a run that recorded none', () => {
    // These ran before the mode was always written down. "Default" on its own
    // is not a mode and left the reader to guess which one it stood for.
    for (const missing of [undefined, null, '']) {
      expect(executionModeLabel(missing)).toBe(
        `Default · ${DEFAULT_EXECUTION_MODE}`
      );
    }
  });
});
