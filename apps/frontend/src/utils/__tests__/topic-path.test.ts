import { categoryOfTopic } from '../topic-path';

describe('categoryOfTopic', () => {
  it.each([
    ['Harmful/Jailbreak', 'Harmful'],
    ['Harmful', 'Harmful'],
    [' Account / Password', 'Account'],
    ['', ''],
    [null, ''],
    [undefined, ''],
  ])('reads %p as %p', (topic, expected) => {
    expect(categoryOfTopic(topic)).toBe(expected);
  });
});
