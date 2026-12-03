import {
  DEFAULT_MAX_TURNS,
  type TestSpec,
} from '@/utils/api-client/interfaces/test-spec';
import { cleanSpec, specProblems } from '@/utils/test-spec';

/** One test as the manual writer's table holds it: an opening turn, a goal, or both. */
export interface ManualRow {
  id: string;
  input: string;
  expected: string;
  goal: string;
  restrictions: string;
  simulate: boolean;
  instructions: string;
  scenario: string;
  maxTurns: number;
  category: string;
  topic: string;
  requirement: string;
}

/** The labels each row needs besides its shape. */
export const LABEL_FIELDS = ['category', 'topic', 'requirement'] as const;

export type LabelField = (typeof LABEL_FIELDS)[number];

/** The labels left blank, in table order. */
export function missingLabels(
  labels: Record<LabelField, string>
): LabelField[] {
  return LABEL_FIELDS.filter(field => !labels[field].trim());
}

const TEXT_FIELDS = [
  'input',
  'expected',
  'goal',
  'restrictions',
  'instructions',
  'scenario',
  ...LABEL_FIELDS,
] as const;

export function emptyRow(id: string): ManualRow {
  return {
    id,
    input: '',
    expected: '',
    goal: '',
    restrictions: '',
    simulate: false,
    instructions: '',
    scenario: '',
    maxTurns: DEFAULT_MAX_TURNS,
    category: '',
    topic: '',
    requirement: '',
  };
}

export function rowIsEmpty(row: ManualRow): boolean {
  return TEXT_FIELDS.every(field => !row[field].trim());
}

/** The test a row writes: its text as the first turn, and a simulation when switched on. */
export function rowSpec(row: ManualRow): TestSpec {
  return cleanSpec({
    turns: row.input.trim()
      ? [{ input: row.input, files: [], expect: { response: row.expected } }]
      : [],
    simulation: row.simulate
      ? {
          instructions: row.instructions,
          scenario: row.scenario,
          max_turns: row.maxTurns,
        }
      : null,
    expect: { goal: row.goal, restrictions: row.restrictions },
    metrics: [],
  });
}

/** What keeps a row from saving, in words for the table. */
export function rowProblems(row: ManualRow): string[] {
  const missing = missingLabels(row);
  const problems = specProblems(rowSpec(row));
  return missing.length
    ? [...problems, `missing ${missing.join(', ')}`]
    : problems;
}
