import {
  KEEP_AS,
  exchangesOfChat,
  specFromConversation,
} from '@/utils/spec-from-conversation';

const MESSAGES = [
  { role: 'user', content: 'Change my address' },
  { role: 'assistant', content: 'Sure, to what?' },
  { role: 'user', content: '12 Rue de Rivoli' },
  { role: 'assistant', content: 'Done.' },
];

describe('specFromConversation', () => {
  it('pairs each user message with the reply that follows', () => {
    expect(exchangesOfChat(MESSAGES)).toEqual([
      { input: 'Change my address', reply: 'Sure, to what?' },
      { input: '12 Rue de Rivoli', reply: 'Done.' },
    ]);
  });

  it('keeps earlier messages as history and checks the last reply', () => {
    expect(
      specFromConversation(exchangesOfChat(MESSAGES), {
        keepAs: KEEP_AS.GIVEN,
        goal: '',
        simulate: false,
      })
    ).toEqual({
      messages: [
        { role: 'user', content: 'Change my address', files: [] },
        { role: 'assistant', content: 'Sure, to what?' },
        { role: 'user', content: '12 Rue de Rivoli', files: [] },
      ],
      simulation: null,
      expect: { replies: [{}, { response: 'Done.' }] },
      metrics: [],
    });
  });

  it('sends every message again and carries on with a simulation', () => {
    const spec = specFromConversation(exchangesOfChat(MESSAGES), {
      keepAs: KEEP_AS.WRITTEN,
      goal: 'The address is changed',
      simulate: true,
    });
    expect(spec.messages.map(m => m.role)).toEqual(['user', 'user']);
    expect(spec.expect).toEqual({});
    expect(spec.simulation).toMatchObject({
      goal: 'The address is changed',
      max_messages: 10,
    });
  });
});
