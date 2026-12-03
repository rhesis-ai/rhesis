import {
  DEFAULT_GENERATION_CONTENT,
  GENERATION_CONTENT_OPTIONS,
  GenerationContent,
  isGenerationContent,
  normalizeGenerationContent,
} from '../generation-content';

describe('generation content', () => {
  it('matches the backend values', () => {
    expect(Object.values(GenerationContent)).toEqual([
      'questions',
      'conversations',
      'both',
    ]);
  });

  it('defaults to questions', () => {
    expect(DEFAULT_GENERATION_CONTENT).toBe(GenerationContent.QUESTIONS);
  });

  it('lists an option with a label for every value', () => {
    expect(GENERATION_CONTENT_OPTIONS.map(o => o.value)).toEqual(
      Object.values(GenerationContent)
    );
    GENERATION_CONTENT_OPTIONS.forEach(option => {
      expect(option.label).toBeTruthy();
    });
  });

  it.each(['questions', 'conversations', 'both'])('accepts %s', value => {
    expect(isGenerationContent(value)).toBe(true);
    expect(normalizeGenerationContent(value)).toBe(value);
  });

  it.each([null, undefined, '', 'Single-Turn', 'Multi-Turn', 'QUESTIONS'])(
    'falls back to the default for %p',
    value => {
      expect(isGenerationContent(value)).toBe(false);
      expect(normalizeGenerationContent(value)).toBe(
        DEFAULT_GENERATION_CONTENT
      );
    }
  );
});
