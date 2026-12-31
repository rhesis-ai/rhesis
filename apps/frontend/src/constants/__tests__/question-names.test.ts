import { readFileSync } from 'fs';
import { join } from 'path';
import {
  namesIn,
  offeredNames,
  QUESTION_NAME,
  questionProblem,
  questionRuns,
} from '@/constants/question-names';

const SDK_NAMES = join(
  __dirname,
  '../../../../../sdk/src/rhesis/sdk/metrics/mentions.py'
);

it('has the names of the SDK', () => {
  const source = readFileSync(SDK_NAMES, 'utf8');
  const names = [...source.matchAll(/^ {4}[A-Z_]+ = "(expected\.\w+)"$/gm)].map(
    match => match[1]
  );
  expect(names.sort()).toEqual(Object.values(QUESTION_NAME).sort());
});

it('offers what a judge of the target can be given', () => {
  expect(offeredNames('turn')).toEqual([
    'expected.response',
    'expected.tool_calls',
  ]);
  // A multi-turn test has a goal, and no expected response.
  expect(offeredNames('conversation')).toContain('expected.goal');
  expect(offeredNames('conversation')).not.toContain('expected.response');
  expect(offeredNames('tool_call')).toEqual([]);
  for (const on of ['turn', 'conversation', 'run']) {
    for (const name of offeredNames(on)) {
      expect(questionProblem(`{{ ${name} }}`, on)).toBeNull();
    }
  }
});

it('says why a text cannot be saved', () => {
  expect(questionProblem('{{ expected.answer }}', 'turn')).toContain(
    '“expected.answer”'
  );
  expect(questionProblem('{{ expected.response }}', 'conversation')).toContain(
    'multi-turn'
  );
  expect(questionProblem('{{ expected.tool_calls }}', 'agent')).toContain(
    'single step'
  );
});

it('leaves other braces alone', () => {
  const text = 'Fill {{ name }} and {{ context }}, as in {"a": {"b": 1}}';
  expect(questionProblem(text, 'turn')).toBeNull();
  expect(namesIn(text)).toEqual([]);
  expect(questionRuns(text)).toBeNull();
});

it('says when the metric runs', () => {
  expect(
    questionRuns('{{ expected.goal }} within {{ expected.restrictions }}')
  ).toBe(
    'Runs only when the test has a goal and restrictions. Otherwise the result is Not applicable.'
  );
});
