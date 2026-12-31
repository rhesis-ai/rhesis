import {
  DEFAULT_GENERATION_SIMULATIONS,
  GENERATION_SIMULATIONS_OPTIONS,
  GenerationSimulations,
  isGenerationSimulations,
  normalizeGenerationSimulations,
  plannedTestsLabel,
} from '../generation-simulations';

describe('generation simulations', () => {
  it('offers scripted or simulated tests, not a mix', () => {
    expect(Object.values(GenerationSimulations)).toEqual(['none', 'all']);
  });

  it('defaults to none', () => {
    expect(DEFAULT_GENERATION_SIMULATIONS).toBe(GenerationSimulations.NONE);
  });

  it('labels each choice as the picker shows it', () => {
    expect(GENERATION_SIMULATIONS_OPTIONS.map(o => o.label)).toEqual([
      'Scripted tests',
      'Simulated tests',
    ]);
  });

  it('reads only known values', () => {
    expect(isGenerationSimulations('all')).toBe(true);
    expect(isGenerationSimulations('simulated')).toBe(false);
    expect(normalizeGenerationSimulations('bogus')).toBe('none');
    expect(normalizeGenerationSimulations('mixed')).toBe('none');
  });

  it('names what a plan asks for, a mix included', () => {
    expect(plannedTestsLabel('all')).toBe('simulated tests');
    expect(plannedTestsLabel('mixed')).toBe('scripted and simulated tests');
    expect(plannedTestsLabel(undefined)).toBe('scripted tests');
  });
});
