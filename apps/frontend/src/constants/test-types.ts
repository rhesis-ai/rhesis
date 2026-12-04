/**
 * TODO(unified-tests): the old test types, kept only for generation, import, OWASP and the
 * trace filter until stream 5 stops them asking for a type. Tests and results read the facet instead.
 */

/** Test type constants aligned with backend initial_data.json. */
export const TEST_TYPES = {
  SINGLE_TURN: 'Single-Turn',
  MULTI_TURN: 'Multi-Turn',
} as const;

export type TestTypeValue = (typeof TEST_TYPES)[keyof typeof TEST_TYPES];

/** Filter/dropdown options — label matches the canonical value. */
export const TEST_TYPE_FILTER_OPTIONS: {
  label: TestTypeValue;
  value: TestTypeValue;
}[] = [
  { label: TEST_TYPES.SINGLE_TURN, value: TEST_TYPES.SINGLE_TURN },
  { label: TEST_TYPES.MULTI_TURN, value: TEST_TYPES.MULTI_TURN },
];

const TEST_TYPE_ALIASES: Record<string, TestTypeValue> = {
  single_turn: TEST_TYPES.SINGLE_TURN,
  multi_turn: TEST_TYPES.MULTI_TURN,
};

/** Normalize legacy or variant test type strings to canonical values. */
export function normalizeTestType(
  value: string | undefined | null,
  fallback: TestTypeValue = TEST_TYPES.SINGLE_TURN
): TestTypeValue {
  const valueLower = value?.toLowerCase();
  if (!valueLower) return fallback;
  return (
    TEST_TYPE_ALIASES[valueLower] ??
    Object.values(TEST_TYPES).find(type => type.toLowerCase() === valueLower) ??
    fallback
  );
}
