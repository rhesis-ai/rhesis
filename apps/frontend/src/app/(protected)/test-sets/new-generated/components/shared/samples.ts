import type {
  GeneratedTest,
  GeneratedTestSource,
} from '@/utils/api-client/interfaces/test-set';
import { GenerationContent } from '@/constants/generation-content';
import type { AnyTestSample, SampleContext } from './types';

/** What a single sample is, shown on its card. */
export const SAMPLE_KIND_LABELS: Record<AnyTestSample['testType'], string> = {
  'Single-Turn': 'Question',
  'Multi-Turn': 'Conversation',
};

/** The content to ask for when regenerating one sample of this kind. */
export const SAMPLE_KIND_CONTENT: Record<
  AnyTestSample['testType'],
  GenerationContent
> = {
  'Single-Turn': GenerationContent.QUESTIONS,
  'Multi-Turn': GenerationContent.CONVERSATIONS,
};

/** The text a sample is about: the prompt of a question, the goal of a conversation. */
export function sampleText(sample: AnyTestSample): string {
  return sample.testType === 'Multi-Turn' ? sample.prompt.goal : sample.prompt;
}

function toContext(sources?: GeneratedTestSource[]): SampleContext[] {
  return (sources ?? [])
    .map(source => ({
      name: source.name || source.source || source.title || '',
      description: source.description || '',
      content: source.content || '',
    }))
    .filter(src => src.name.trim().length > 0);
}

/**
 * Turns a generated test into a sample. The kind comes from the test itself,
 * since one run can return both questions and conversations.
 */
export function generatedTestToSample(
  test: GeneratedTest,
  id: string
): AnyTestSample {
  const base = {
    id,
    requirement: test.requirement ?? '',
    topic: test.topic ?? '',
    rating: null,
    feedback: '',
    context: toContext(test.metadata?.sources),
  };

  if (test.simulation) {
    return {
      ...base,
      testType: 'Multi-Turn',
      prompt: {
        goal: test.expect?.goal ?? '',
        instructions: test.simulation.instructions ?? '',
        restrictions: test.expect?.restrictions ?? '',
        scenario: test.simulation.scenario ?? '',
      },
    };
  }

  return {
    ...base,
    testType: 'Single-Turn',
    prompt: test.turns?.[0]?.input ?? '',
  };
}
