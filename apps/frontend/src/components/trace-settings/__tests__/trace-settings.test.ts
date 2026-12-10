import {
  formatRate,
  formatRetention,
  positiveNumber,
  retentionChoices,
  samplingChoices,
  shortestRetention,
} from '../trace-settings';

describe('trace settings choices', () => {
  it('offers retention up to the ceiling, without the inherited window', () => {
    expect(retentionChoices(30, 30, null)).toEqual([7, 14]);
    expect(retentionChoices(30, null, null)).toEqual([7, 14, 30]);
    expect(retentionChoices(365, 90, null)).toEqual([7, 14, 30, 183, 365]);
    expect(retentionChoices(null, null, null)).toEqual([
      7, 14, 30, 90, 183, 365,
    ]);
  });

  it('keeps a stored value the list does not offer', () => {
    expect(retentionChoices(30, 30, 3)).toEqual([3, 7, 14]);
    expect(samplingChoices(0.3, false)).toEqual([0.5, 0.3, 0.25, 0.1, 0.01]);
  });

  it('offers 100% only where going back to every trace means something', () => {
    expect(samplingChoices(null, true)[0]).toBe(1);
    expect(samplingChoices(null, false)).not.toContain(1);
  });

  it('labels long windows in months and years', () => {
    expect(formatRetention(30)).toBe('30 days');
    expect(formatRetention(183)).toBe('6 months');
    expect(formatRetention(365)).toBe('1 year');
    expect(formatRetention(1095)).toBe('3 years');
  });

  it('resolves the shortest window that is set', () => {
    expect(shortestRetention(null, 30, 7)).toBe(7);
    expect(shortestRetention(null, undefined)).toBeNull();
  });

  it('reads only positive numbers', () => {
    expect(positiveNumber('7')).toBe(7);
    expect(positiveNumber(0)).toBeNull();
    expect(positiveNumber('junk')).toBeNull();
    expect(formatRate(0.01)).toBe('1%');
  });
});
