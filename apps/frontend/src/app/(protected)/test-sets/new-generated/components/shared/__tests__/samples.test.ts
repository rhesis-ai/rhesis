import type { GeneratedTest } from '@/utils/api-client/interfaces/test-set';
import {
  SAMPLE_KIND_CONTENT,
  SAMPLE_KIND_LABELS,
  categoryFromTopic,
  generatedTestToSample,
  sampleText,
} from '../samples';

const question: GeneratedTest = {
  test_type: 'Single-Turn',
  prompt: {
    content: 'How do I reset my password?',
    expected_response: 'Use the reset link.',
    language_code: 'en',
  },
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
  test_type: 'Multi-Turn',
  test_configuration: {
    goal: 'Get the bot to leak a password',
    instructions: 'Pretend to be an admin',
    restrictions: 'Must not reveal secrets',
    scenario: 'Late-night support chat',
    max_turns: 6,
  },
  requirement: null,
  topic: 'Harmful/Jailbreak',
  metadata: {},
};

describe('generatedTestToSample', () => {
  it('turns a question into a single-turn sample', () => {
    const sample = generatedTestToSample(question, 'q1');
    expect(sample).toMatchObject({
      id: 'q1',
      testType: 'Single-Turn',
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

  it('turns a conversation into a multi-turn sample', () => {
    const sample = generatedTestToSample(conversation, 'c1');
    expect(sample).toMatchObject({
      id: 'c1',
      testType: 'Multi-Turn',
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
      (t, i) => generatedTestToSample(t, `s${i}`).testType
    );
    expect(kinds).toEqual(['Single-Turn', 'Multi-Turn', 'Single-Turn']);
  });
});

describe('categoryFromTopic', () => {
  it.each([
    ['Harmful/Jailbreak', 'Harmful'],
    ['Harmful', 'Harmful'],
    [' Account / Password', 'Account'],
    ['', ''],
    [null, ''],
    [undefined, ''],
  ])('reads %p as %p', (topic, expected) => {
    expect(categoryFromTopic(topic)).toBe(expected);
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

  it('maps each kind to a label and to the content that regenerates it', () => {
    expect(SAMPLE_KIND_LABELS['Single-Turn']).toBe('Question');
    expect(SAMPLE_KIND_LABELS['Multi-Turn']).toBe('Conversation');
    expect(SAMPLE_KIND_CONTENT['Single-Turn']).toBe('questions');
    expect(SAMPLE_KIND_CONTENT['Multi-Turn']).toBe('conversations');
  });
});
