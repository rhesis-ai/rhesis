import { describeRescoreStrip, rescoreCells } from '../rescore-strip';

const progress = (
  passed: number,
  failed: number,
  error = 0,
  notApplicable = 0
) => ({ name: 'Tone', passed, failed, error, notApplicable });

describe('rescoreCells', () => {
  it('shows nothing judged before the job reports anything', () => {
    expect(rescoreCells(4, progress(0, 0), 0)).toEqual([
      'pending',
      'pending',
      'pending',
      'pending',
    ]);
  });

  it('carries exactly the failures the job counted', () => {
    const cells = rescoreCells(10, progress(6, 2), 0);

    expect(cells.filter(c => c === 'failed')).toHaveLength(2);
    expect(cells.filter(c => c === 'passed')).toHaveLength(6);
    expect(cells.filter(c => c === 'pending')).toHaveLength(2);
  });

  it('leaves no trace waiting that errored or had nothing to judge', () => {
    expect(rescoreCells(4, progress(1, 1, 1, 1), 0).sort()).toEqual([
      'error',
      'failed',
      'na',
      'passed',
    ]);
    expect(rescoreCells(3, progress(0, 0, 3), 0)).toEqual([
      'error',
      'error',
      'error',
    ]);
  });

  it('carries every count exactly, spread over the strip', () => {
    const cells = rescoreCells(100, progress(50, 20, 10, 15), 5);
    const count = (state: string) => cells.filter(c => c === state).length;

    expect(count('passed')).toBe(50);
    expect(count('failed')).toBe(20);
    expect(count('error')).toBe(10);
    expect(count('na')).toBe(15);
    expect(count('evaluating')).toBe(5);
    // Each half of the 95 decided cells has some of both.
    for (const half of [cells.slice(0, 47), cells.slice(47, 95)]) {
      expect(half).toContain('error');
      expect(half).toContain('na');
    }
  });

  it('spreads the failures rather than bunching them at the front', () => {
    const cells = rescoreCells(8, progress(4, 4), 0);

    expect(cells.slice(0, 8)).not.toEqual([
      'failed',
      'failed',
      'failed',
      'failed',
      'passed',
      'passed',
      'passed',
      'passed',
    ]);
    expect(cells.filter(c => c === 'failed')).toHaveLength(4);
  });

  it('marks what is being judged right now, but never past the end', () => {
    expect(rescoreCells(6, progress(2, 0), 3)).toEqual([
      'passed',
      'passed',
      'evaluating',
      'evaluating',
      'evaluating',
      'pending',
    ]);
    expect(rescoreCells(3, progress(2, 0), 5)).toEqual([
      'passed',
      'passed',
      'evaluating',
    ]);
  });

  it('never claims more judged than there are traces', () => {
    const cells = rescoreCells(2, progress(5, 5), 0);

    expect(cells).toHaveLength(2);
    expect(cells.every(c => c === 'passed' || c === 'failed')).toBe(true);
    expect(rescoreCells(2, progress(0, 1, 5, 5), 3)).toHaveLength(2);
  });
});

describe('describeRescoreStrip', () => {
  it('says the counts a canvas cannot', () => {
    expect(describeRescoreStrip(40, progress(14, 6))).toBe(
      'Tone: 20 of 40 traces judged, 14 passed, 6 failed'
    );
  });

  it('counts errored and not applicable traces apart from the judged ones', () => {
    expect(describeRescoreStrip(40, progress(14, 6, 2, 3))).toBe(
      'Tone: 20 of 40 traces judged, 14 passed, 6 failed, 2 errored, 3 not applicable'
    );
    expect(describeRescoreStrip(40, progress(14, 6, 0, 3))).toBe(
      'Tone: 20 of 40 traces judged, 14 passed, 6 failed, 3 not applicable'
    );
  });
});
