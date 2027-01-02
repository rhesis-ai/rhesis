export const TAB = { WHY: 'why', TESTS: 'tests', RUNS: 'runs' } as const;

export const COMPARISON_TABS = [
  { key: TAB.WHY, label: 'What changed' },
  { key: TAB.TESTS, label: 'Tests' },
  { key: TAB.RUNS, label: 'Run details' },
];
