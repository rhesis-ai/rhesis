import type {
  GeneratedTest,
  GeneratedTestSource,
} from '@/utils/api-client/interfaces/test-set';
import { isUser } from '@/utils/test-spec';
import type { SampleContext, TestSample } from './types';

/** The text a sample is about: its goal, or else its first user message. */
export function sampleText(sample: TestSample): string {
  return (
    sample.spec.simulation?.goal ||
    sample.spec.messages.find(isUser)?.content ||
    ''
  );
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

/** A generated test as a sample, keeping every message it wrote. */
export function generatedTestToSample(
  test: GeneratedTest,
  id: string
): TestSample {
  return {
    id,
    spec: {
      messages: test.messages ?? [],
      simulation: test.simulation ?? null,
      expect: test.expect ?? {},
    },
    requirement: test.requirement ?? '',
    topic: test.topic ?? '',
    rating: null,
    feedback: '',
    context: toContext(test.metadata?.sources),
  };
}
