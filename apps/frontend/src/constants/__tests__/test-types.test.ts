import {
  TEST_TYPES,
  TEST_TYPE_FILTER_OPTIONS,
  normalizeTestType,
} from '../test-types';

describe('normalizeTestType', () => {
  it('returns canonical values for known inputs, case-insensitively', () => {
    expect(normalizeTestType('Single-Turn')).toBe(TEST_TYPES.SINGLE_TURN);
    expect(normalizeTestType('MULTI-TURN')).toBe(TEST_TYPES.MULTI_TURN);
    expect(normalizeTestType('multi_turn')).toBe(TEST_TYPES.MULTI_TURN);
  });

  it('falls back for unknown values', () => {
    expect(normalizeTestType('unknown')).toBe(TEST_TYPES.SINGLE_TURN);
    expect(normalizeTestType(null, TEST_TYPES.MULTI_TURN)).toBe(
      TEST_TYPES.MULTI_TURN
    );
  });
});

describe('TEST_TYPE_FILTER_OPTIONS', () => {
  it('uses hyphenated labels matching canonical values', () => {
    expect(TEST_TYPE_FILTER_OPTIONS).toEqual([
      { label: 'Single-Turn', value: 'Single-Turn' },
      { label: 'Multi-Turn', value: 'Multi-Turn' },
    ]);
  });
});
