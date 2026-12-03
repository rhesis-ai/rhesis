import {
  KEEP_AS,
  specFromConversation,
  turnsOf,
} from '@/utils/spec-from-conversation';

const MESSAGES = [
  { role: 'user', content: 'Change my address' },
  { role: 'assistant', content: 'Sure, to what?' },
  { role: 'user', content: '12 Rue de Rivoli' },
  { role: 'assistant', content: 'Done.' },
];

describe('specFromConversation', () => {
  it('pairs each user message with the reply that follows', () => {
    expect(turnsOf(MESSAGES)).toEqual([
      { input: 'Change my address', reply: 'Sure, to what?' },
      { input: '12 Rue de Rivoli', reply: 'Done.' },
    ]);
  });

  it('keeps earlier turns as given history and checks the last reply', () => {
    expect(
      specFromConversation(turnsOf(MESSAGES), {
        keepAs: KEEP_AS.GIVEN,
        goal: '',
        simulate: false,
      })
    ).toEqual({
      turns: [
        {
          input: 'Change my address',
          files: [],
          reply: 'Sure, to what?',
          expect: {},
        },
        { input: '12 Rue de Rivoli', files: [], expect: { response: 'Done.' } },
      ],
      simulation: null,
      expect: {},
      metrics: [],
    });
  });

  it('sends every turn again and carries on with a simulation', () => {
    const spec = specFromConversation(turnsOf(MESSAGES), {
      keepAs: KEEP_AS.WRITTEN,
      goal: 'The address is changed',
      simulate: true,
    });
    expect(spec.turns.map(t => t.reply)).toEqual([undefined, undefined]);
    expect(spec.turns[1].expect).toEqual({});
    expect(spec.simulation).toMatchObject({ max_turns: 10 });
    expect(spec.expect.goal).toBe('The address is changed');
  });
});
