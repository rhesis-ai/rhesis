import { categoryOfTopic, formatTopic, topicLevels } from '../topic-path';

describe('topicLevels', () => {
  it.each([
    [{ name: 'x', levels: ['Harmful', 'Jailbreak'] }, ['Harmful', 'Jailbreak']],
    [{ name: 'Harmful › Jailbreak' }, ['Harmful', 'Jailbreak']],
    ['Harmful > Jailbreak', ['Harmful', 'Jailbreak']],
    ['Jailbreak/DAN', ['Jailbreak/DAN']],
    ['', []],
    [null, []],
    [undefined, []],
  ])('reads %p as %p', (topic, expected) => {
    expect(topicLevels(topic)).toEqual(expected);
  });
});

describe('formatTopic', () => {
  it('joins the levels as a breadcrumb', () => {
    expect(formatTopic({ name: '', levels: ['Harmful', 'Jailbreak'] })).toBe(
      'Harmful › Jailbreak'
    );
  });
});

describe('categoryOfTopic', () => {
  it.each([
    [
      { name: 'Harmful › Jailbreak', levels: ['Harmful', 'Jailbreak'] },
      'Harmful',
    ],
    ['Account/Password', 'Account/Password'],
    [null, ''],
  ])('reads %p as %p', (topic, expected) => {
    expect(categoryOfTopic(topic)).toBe(expected);
  });
});
