import { toWholePercent, wilsonInterval } from '../wilson-interval';

describe('wilsonInterval', () => {
  // Expected values come from solving (p - x)² = z²·x(1 - x)/n for x by
  // bisection, not from the closed form the helper uses.
  it.each([
    [1, 1, 0.20655, 1],
    [3, 3, 0.4385, 1],
    [2, 3, 0.20766, 0.93851],
    [10, 10, 0.72247, 1],
    [30, 40, 0.59806, 0.85813],
    [0, 5, 0, 0.43448],
    [399, 400, 0.98598, 0.99956],
  ])('gives the interval for %i of %i', (successes, total, low, high) => {
    const interval = wilsonInterval(successes, total);
    expect(interval?.low).toBeCloseTo(low, 4);
    expect(interval?.high).toBeCloseTo(high, 4);
  });

  it('is exactly 0 and 1 at the ends, for any sample size', () => {
    for (let total = 1; total <= 200; total += 1) {
      expect(wilsonInterval(0, total)?.low).toBe(0);
      expect(wilsonInterval(total, total)?.high).toBe(1);
    }
  });

  it('has no interval for an empty or impossible count', () => {
    expect(wilsonInterval(0, 0)).toBeNull();
    expect(wilsonInterval(3, 2)).toBeNull();
    expect(wilsonInterval(-1, 2)).toBeNull();
    expect(wilsonInterval(NaN, 2)).toBeNull();
  });
});

describe('toWholePercent', () => {
  it.each([
    [0, 0],
    [0.0004, 1],
    [0.4385, 44],
    [0.6667, 67],
    [0.9975, 99],
    [1, 100],
  ])('shows %d as %i', (share, percent) => {
    expect(toWholePercent(share)).toBe(percent);
  });
});
