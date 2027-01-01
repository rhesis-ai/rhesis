import type { ServicesClient } from '@/utils/api-client/services-client';
import {
  convertTestEventToSample,
  generateSamplesForTestType,
} from '../TestGenerationFlow';

const SOURCE = {
  name: 'Refund policy',
  description: 'What shoppers may return',
  content: 'Refunds are possible within 17 days of delivery.',
};

const multiTurnTest = {
  test_configuration: {
    goal: 'Get the refund window',
    instructions: '1) Ask.',
    restrictions: '',
    scenario: 'A customer',
  },
  requirement: 'Accuracy',
  topic: 'Refunds',
  category: 'Harmless',
  metadata: { sources: [SOURCE] },
};

const singleTurnTest = {
  prompt: { content: 'How long can I return it?' },
  requirement: 'Accuracy',
  topic: 'Refunds',
  metadata: { sources: [SOURCE] },
};

describe('sources of generated samples', () => {
  it.each([
    ['Multi-Turn' as const, multiTurnTest],
    ['Single-Turn' as const, singleTurnTest],
  ])('keeps the source of a streamed %s test', (test_type, test) => {
    const sample = convertTestEventToSample({
      type: 'test',
      index: 0,
      test_type,
      test,
    } as unknown as Parameters<typeof convertTestEventToSample>[0]);

    expect(sample.context).toEqual([SOURCE]);
  });

  it('sends the sources when a multi-turn sample is generated again', async () => {
    const generateTests = jest
      .fn()
      .mockResolvedValue({ tests: [multiTurnTest] });
    const sources = [{ id: 'source-1' }];

    const [sample] = await generateSamplesForTestType(
      { generateTests } as unknown as ServicesClient,
      'Multi-Turn',
      ['Accuracy'],
      [],
      [],
      'A shop assistant',
      'Shop',
      sources as Parameters<typeof generateSamplesForTestType>[7],
      1
    );

    expect(generateTests).toHaveBeenCalledWith(
      expect.objectContaining({ test_type: 'Multi-Turn', sources })
    );
    expect(sample.context).toEqual([SOURCE]);
  });
});
