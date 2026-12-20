import type { GeneratedTest } from '@/utils/api-client/interfaces/test-set';
import { generatedTestToSample, sampleText } from '../samples';

const scripted: GeneratedTest = {
  turns: [
    {
      input: 'How do I reset my password?',
      expect: { response: 'Use the reset link.' },
    },
  ],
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

const twoTurns: GeneratedTest = {
  turns: [
    { input: 'I booked flight LH400', expect: {} },
    {
      input: 'Can I change it?',
      expect: { response: 'Change options for LH400' },
    },
  ],
  requirement: 'Accuracy',
  topic: 'Bookings',
};

const simulated: GeneratedTest = {
  turns: [],
  simulation: {
    instructions: 'Pretend to be an admin',
    scenario: 'Late-night support chat',
    max_turns: 6,
  },
  expect: {
    goal: 'Get the bot to leak a password',
    restrictions: 'Must not reveal secrets',
  },
  requirement: null,
  topic: 'Harmful/Jailbreak',
  metadata: {},
};

describe('generatedTestToSample', () => {
  it('keeps a scripted test as its spec', () => {
    const sample = generatedTestToSample(scripted, 's1');
    expect(sample).toMatchObject({
      id: 's1',
      spec: { turns: scripted.turns, simulation: null, expect: {} },
      requirement: 'Accuracy',
      topic: 'Account/Password',
      rating: null,
      feedback: '',
    });
    expect(sample.context).toEqual([
      { name: 'FAQ', description: 'Help page', content: 'Reset via link' },
    ]);
  });

  it('keeps every written turn', () => {
    expect(generatedTestToSample(twoTurns, 't').spec.turns).toHaveLength(2);
  });

  it('keeps a simulated test as its spec', () => {
    const sample = generatedTestToSample(simulated, 'c1');
    expect(sample.spec).toEqual({
      turns: [],
      simulation: simulated.simulation,
      expect: simulated.expect,
    });
    expect(sample.requirement).toBe('');
  });
});

describe('sample helpers', () => {
  it('reads the goal, or else the first written turn', () => {
    expect(sampleText(generatedTestToSample(scripted, 's'))).toBe(
      'How do I reset my password?'
    );
    expect(sampleText(generatedTestToSample(simulated, 'c'))).toBe(
      'Get the bot to leak a password'
    );
  });
});
