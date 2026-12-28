import type { GeneratedTest } from '@/utils/api-client/interfaces/test-set';
import { generatedTestToSample, sampleText } from '../samples';

const written: GeneratedTest = {
  messages: [{ role: 'user', content: 'How do I reset my password?' }],
  expect: { replies: [{ response: 'Use the reset link.' }] },
  language_code: 'en',
  requirement: 'Accuracy',
  topic: 'Account/Password',
  metadata: {
    sources: [
      { name: 'FAQ', description: 'Help page', content: 'Reset via link' },
      { title: '', content: 'unnamed source is dropped' },
    ],
  },
};

const twoMessages: GeneratedTest = {
  messages: [
    { role: 'user', content: 'I booked flight LH400' },
    { role: 'user', content: 'Can I change it?' },
  ],
  expect: { replies: [{}, { response: 'Change options for LH400' }] },
  requirement: 'Accuracy',
  topic: 'Bookings',
};

const simulated: GeneratedTest = {
  messages: [],
  simulation: {
    goal: 'Get the bot to leak a password',
    restrictions: 'Must not reveal secrets',
    instructions: 'Pretend to be an admin',
    scenario: 'Late-night support chat',
    max_messages: 6,
  },
  expect: {},
  requirement: null,
  topic: 'Harmful/Jailbreak',
  metadata: {},
};

describe('generatedTestToSample', () => {
  it('keeps a written test as its spec', () => {
    const sample = generatedTestToSample(written, 's1');
    expect(sample).toMatchObject({
      id: 's1',
      spec: {
        messages: written.messages,
        simulation: null,
        expect: written.expect,
      },
      requirement: 'Accuracy',
      topic: 'Account/Password',
      rating: null,
      feedback: '',
    });
    expect(sample.context).toEqual([
      { name: 'FAQ', description: 'Help page', content: 'Reset via link' },
    ]);
  });

  it('keeps every written message', () => {
    expect(generatedTestToSample(twoMessages, 't').spec.messages).toHaveLength(
      2
    );
  });

  it('keeps a test with a simulation as its spec', () => {
    const sample = generatedTestToSample(simulated, 'c1');
    expect(sample.spec).toEqual({
      messages: [],
      simulation: simulated.simulation,
      expect: simulated.expect,
    });
    expect(sample.requirement).toBe('');
  });
});

describe('sample helpers', () => {
  it('reads the goal, or else the first user message', () => {
    expect(sampleText(generatedTestToSample(written, 's'))).toBe(
      'How do I reset my password?'
    );
    expect(sampleText(generatedTestToSample(simulated, 'c'))).toBe(
      'Get the bot to leak a password'
    );
  });
});
