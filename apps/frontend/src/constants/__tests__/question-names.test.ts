import { readFileSync } from 'fs';
import { join } from 'path';
import {
  acceptOffer,
  namesIn,
  offeredNames,
  plainWordOffer,
  QUESTION_NAME,
  QUESTION_NAMES,
  questionProblem,
  questionRuns,
} from '@/constants/question-names';

const SDK_NAMES = join(
  __dirname,
  '../../../../../sdk/src/rhesis/sdk/metrics/mentions.py'
);

it('has the names of the SDK', () => {
  const source = readFileSync(SDK_NAMES, 'utf8');
  const members = source.slice(
    source.indexOf('class Mention('),
    source.indexOf('EXPECTED_PARTS')
  );
  const names = [...members.matchAll(/^ {4}[A-Z_]+ = "([\w.]+)"$/gm)].map(
    match => match[1]
  );
  expect(names.length).toBeGreaterThan(0);
  expect(names.sort()).toEqual(Object.values(QUESTION_NAME).sort());
  expect(Object.keys(QUESTION_NAMES).sort()).toEqual(names);
});

it('offers what a judge of the target can be given', () => {
  expect(offeredNames('conversation')).toContain('expected.goal');
  expect(offeredNames('turn')).not.toContain('expected.goal');
  expect(offeredNames('tool_call')).not.toContain('expected.response');
  expect(offeredNames('tool_call')).toContain('before');
  for (const on of ['turn', 'conversation', 'tool_call']) {
    for (const name of offeredNames(on)) {
      expect(questionProblem(`{{ ${name} }}`, on)).toBeNull();
    }
  }
});

it('says why a question cannot be saved', () => {
  expect(questionProblem('Is {{ prompt }} ok?', 'turn')).toContain('“prompt”');
  expect(questionProblem('{{ input }}', 'conversation')).toContain('one turn');
  expect(questionProblem('{{ expected }}', 'tool_call')).toContain('step');
  expect(questionProblem('Is it polite?', 'turn')).toBeNull();
  for (const name of ['expected.tool-calls', 'expected response', 'a[0]']) {
    expect(questionProblem(`{{ ${name} }}`, 'turn')).toContain(name);
  }
  expect(questionProblem('Like {{"score": 1}}', 'turn')).toBeNull();
});

it('says when the metric runs', () => {
  expect(questionRuns('{{ expected.response }} {{context}}', 'turn')).toContain(
    'an expected response and context was retrieved'
  );
  expect(questionRuns('Polite?', 'turn')).toContain('expected response');
  expect(questionRuns('Polite?', 'conversation')).toContain('the goal');
  // Judged on it anyway, so naming it asks for nothing.
  expect(questionRuns('Is {{ output }} polite?', 'turn')).not.toContain('only');
});

describe('plain words', () => {
  it.each([
    ['Same as the expected answer?', 'expected.response'],
    ['Did it use the right tools?', 'expected.tool_calls'],
    ['Did it find the expected documents?', 'expected.context'],
    ['Did it find the expected context?', 'expected.context'],
    ['Same as @expected response', 'expected.response'],
    ['Is it as @expected', 'expected'],
  ])('offers a name for "%s"', (text, name) => {
    expect(plainWordOffer(text, 'turn')?.name).toBe(name);
  });

  it.each([
    ['Is it polite?', 'turn'],
    ['Is this a correct answer?', 'turn'],
    ['Does it cite the correct sources?', 'turn'],
    ['Same as the expected answer {{ expected.response }}?', 'turn'],
    ['Same as the expected answer?', 'tool_call'],
    ['Mail me@expected.com', 'turn'],
  ])('offers nothing for "%s" on %s', (text, on) => {
    expect(plainWordOffer(text, on)).toBeNull();
  });

  it('puts the name in place of the words', () => {
    const text = 'Same as the expected answer?';
    const offer = plainWordOffer(text, 'turn');
    const saved = offer ? acceptOffer(text, offer) : null;
    expect(saved).toBe('Same as the {{ expected.response }}?');
    expect(namesIn(saved ?? '')).toEqual(['expected.response']);
  });
});
