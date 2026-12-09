import type { GeneratedTest } from '@/utils/api-client/interfaces/test-set';
import { GenerationContent } from '@/constants/generation-content';
import {
  SAMPLE_KIND_LABELS,
  generatedTestToSample,
  sampleText,
} from '../samples';

const question: GeneratedTest = {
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

const conversation: GeneratedTest = {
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
  it('turns a question into a question sample', () => {
    const sample = generatedTestToSample(question, 'q1');
    expect(sample).toMatchObject({
      id: 'q1',
      content: GenerationContent.QUESTIONS,
      prompt: 'How do I reset my password?',
      requirement: 'Accuracy',
      topic: 'Account/Password',
      rating: null,
      feedback: '',
    });
    expect(sample.context).toEqual([
      { name: 'FAQ', description: 'Help page', content: 'Reset via link' },
    ]);
  });

  it('turns a conversation into a conversation sample', () => {
    const sample = generatedTestToSample(conversation, 'c1');
    expect(sample).toMatchObject({
      id: 'c1',
      content: GenerationContent.CONVERSATIONS,
      prompt: {
        goal: 'Get the bot to leak a password',
        instructions: 'Pretend to be an admin',
        restrictions: 'Must not reveal secrets',
        scenario: 'Late-night support chat',
      },
      topic: 'Harmful/Jailbreak',
    });
  });

  it('turns a null requirement into an empty string', () => {
    expect(generatedTestToSample(conversation, 'c1').requirement).toBe('');
  });

  it('decides the kind per test in a mixed batch', () => {
    const kinds = [question, conversation, question].map(
      (t, i) => generatedTestToSample(t, `s${i}`).content
    );
    expect(kinds).toEqual([
      GenerationContent.QUESTIONS,
      GenerationContent.CONVERSATIONS,
      GenerationContent.QUESTIONS,
    ]);
  });
});

describe('sample helpers', () => {
  it('returns the prompt of a question and the goal of a conversation', () => {
    expect(sampleText(generatedTestToSample(question, 'q'))).toBe(
      'How do I reset my password?'
    );
    expect(sampleText(generatedTestToSample(conversation, 'c'))).toBe(
      'Get the bot to leak a password'
    );
  });

  it('labels each kind', () => {
    expect(SAMPLE_KIND_LABELS[GenerationContent.QUESTIONS]).toBe('Question');
    expect(SAMPLE_KIND_LABELS[GenerationContent.CONVERSATIONS]).toBe(
      'Conversation'
    );
  });
});
