import type {
  GeneratedTest,
  GeneratedTestSource,
} from '@/utils/api-client/interfaces/test-set';
import { GenerationContent } from '@/constants/generation-content';
import type { AnyTestSample, SampleContext } from './types';

/** What a single sample is, shown on its card. */
export const SAMPLE_KIND_LABELS: Record<AnyTestSample['content'], string> = {
  [GenerationContent.QUESTIONS]: 'Question',
  [GenerationContent.CONVERSATIONS]: 'Conversation',
};

/** The text a sample is about: the prompt of a question, the goal of a conversation. */
export function sampleText(sample: AnyTestSample): string {
  return sample.content === GenerationContent.CONVERSATIONS
    ? sample.prompt.goal
    : sample.prompt;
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
      content: GenerationContent.CONVERSATIONS,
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
    content: GenerationContent.QUESTIONS,
    prompt: test.turns?.[0]?.input ?? '',
  };
}
