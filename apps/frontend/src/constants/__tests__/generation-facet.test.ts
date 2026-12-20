import {
  DEFAULT_GENERATION_FACET,
  GENERATION_FACET_LABELS,
  GENERATION_FACET_OPTIONS,
  GenerationFacet,
  isGenerationFacet,
  normalizeGenerationFacet,
} from '../generation-facet';

describe('generation facet', () => {
  it('matches the backend values', () => {
    expect(Object.values(GenerationFacet)).toEqual([
      'scripted',
      'simulated',
      'both',
    ]);
  });

  it('defaults to scripted', () => {
    expect(DEFAULT_GENERATION_FACET).toBe(GenerationFacet.SCRIPTED);
  });

  it('labels each choice as the picker shows it', () => {
    expect(GENERATION_FACET_OPTIONS.map(o => o.label)).toEqual([
      'Scripted',
      'Simulated',
      'Both',
    ]);
    expect(GENERATION_FACET_LABELS[GenerationFacet.BOTH]).toBe('Both');
  });

  it.each(['scripted', 'simulated', 'both'])('accepts %s', value => {
    expect(isGenerationFacet(value)).toBe(true);
    expect(normalizeGenerationFacet(value)).toBe(value);
  });

  it.each([null, undefined, '', 'questions', 'conversations', 'Multi-Turn'])(
    'falls back to the default for %p',
    value => {
      expect(isGenerationFacet(value)).toBe(false);
      expect(normalizeGenerationFacet(value)).toBe(DEFAULT_GENERATION_FACET);
    }
  );
});
