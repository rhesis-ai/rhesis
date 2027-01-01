import { describeRescoreStrip, rescoreCells } from '../rescore-strip';

const progress = (
  passed: number,
  failed: number,
  error = 0,
  notApplicable = 0,
  noVerdict = 0
) => ({ name: 'Tone', passed, failed, error, notApplicable, noVerdict });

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

  it('leaves no trace waiting that finished without a verdict', () => {
    const cells = rescoreCells(40, progress(30, 5, 0, 0, 5), 0);
    const count = (state: string) => cells.filter(c => c === state).length;

    expect(count('passed') + count('failed')).toBe(35);
    expect(count('scored')).toBe(5);
    expect(count('pending')).toBe(0);
  });

  it('keeps the traces a running job has not reached waiting', () => {
    const cells = rescoreCells(40, progress(6, 2, 0, 0, 2), 5);
    const count = (state: string) => cells.filter(c => c === state).length;

    expect(count('scored')).toBe(2);
    expect(count('evaluating')).toBe(5);
    expect(count('pending')).toBe(25);
  });

  it('carries every count exactly, spread over the strip', () => {
    const cells = rescoreCells(100, progress(40, 20, 10, 15, 10), 5);
    const count = (state: string) => cells.filter(c => c === state).length;

    expect(count('passed')).toBe(40);
    expect(count('failed')).toBe(20);
    expect(count('error')).toBe(10);
    expect(count('na')).toBe(15);
    expect(count('scored')).toBe(10);
    expect(count('evaluating')).toBe(5);
    // Each half of the 95 decided cells has some of both.
    for (const half of [cells.slice(0, 47), cells.slice(47, 95)]) {
      expect(half).toContain('error');
      expect(half).toContain('na');
      expect(half).toContain('scored');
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
    expect(rescoreCells(2, progress(0, 1, 5, 5, 5), 3)).toHaveLength(2);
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

  it('names the traces without a verdict apart from the other two', () => {
    expect(describeRescoreStrip(40, progress(30, 5, 0, 0, 5))).toBe(
      'Tone: 35 of 40 traces judged, 30 passed, 5 failed, 5 inconclusive'
    );
    expect(describeRescoreStrip(40, progress(14, 6, 2, 3, 4))).toBe(
      'Tone: 20 of 40 traces judged, 14 passed, 6 failed, 2 errored, 3 not applicable, 4 inconclusive'
    );
  });
});
