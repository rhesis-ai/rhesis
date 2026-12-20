import { describeRescoreStrip, rescoreCells } from '../rescore-strip';

const progress = (passed: number, failed: number) => ({
  name: 'Tone',
  passed,
  failed,
});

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
  });
});

describe('describeRescoreStrip', () => {
  it('says the counts a canvas cannot', () => {
    expect(describeRescoreStrip(40, progress(14, 6))).toBe(
      'Tone: 20 of 40 traces judged, 14 passed, 6 failed'
    );
  });
});
