import {
  DEFAULT_MAX_MESSAGES,
  type TestSpec,
} from '@/utils/api-client/interfaces/test-spec';
import type { TestBulkCreate } from '@/utils/api-client/interfaces/tests';
import { cleanSpec, specProblems, userMessage } from '@/utils/test-spec';

/** One test as the manual writer's table holds it: a first message, a simulation, or both. */
export interface ManualRow {
  id: string;
  input: string;
  expected: string;
  goal: string;
  restrictions: string;
  simulate: boolean;
  instructions: string;
  scenario: string;
  maxMessages: number;
  topic: string;
  requirement: string;
}

/** The labels each row needs besides its shape. */
export const LABEL_FIELDS = ['topic', 'requirement'] as const;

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
    maxMessages: DEFAULT_MAX_MESSAGES,
    topic: '',
    requirement: '',
  };
}

export function rowIsEmpty(row: ManualRow): boolean {
  return TEXT_FIELDS.every(field => !row[field].trim());
}

/** The test a row writes: its text as the first message, and a simulation when switched on. */
export function rowSpec(row: ManualRow): TestSpec {
  const hasMessage = !!row.input.trim();
  return cleanSpec({
    messages: hasMessage ? [userMessage(row.input)] : [],
    simulation: row.simulate
      ? {
          goal: row.goal,
          restrictions: row.restrictions,
          instructions: row.instructions,
          scenario: row.scenario,
          max_messages: row.maxMessages,
        }
      : null,
    expect: hasMessage ? { replies: [{ response: row.expected }] } : {},
    metrics: [],
  });
}

/** A row as a test record: its labels and its spec, the shape create and file import take. */
export function rowRecord(row: ManualRow): TestBulkCreate {
  return {
    topic: row.topic.trim(),
    requirement: row.requirement.trim(),
    ...rowSpec(row),
  };
}

/** What keeps a row from saving, in words for the table. */
export function rowProblems(row: ManualRow): string[] {
  const missing = missingLabels(row);
  const problems = specProblems(rowSpec(row));
  return missing.length
    ? [...problems, `missing ${missing.join(', ')}`]
    : problems;
}
