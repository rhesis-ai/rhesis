import type {
  GeneratedTest,
  GeneratedTestSource,
} from '@/utils/api-client/interfaces/test-set';
import type { SampleContext, TestSample } from './types';

/** The text a sample is about: its goal, or else its first written turn. */
export function sampleText(sample: TestSample): string {
  return sample.spec.expect.goal || sample.spec.turns[0]?.input || '';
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

/** Turns a generated test into a sample, keeping every turn it wrote. */
export function generatedTestToSample(
  test: GeneratedTest,
  id: string
): TestSample {
  return {
    id,
    spec: {
      turns: test.turns ?? [],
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
