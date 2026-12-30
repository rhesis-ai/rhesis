import {
  DEFAULT_GENERATION_SIMULATIONS,
  GENERATION_SIMULATIONS_OPTIONS,
  GenerationSimulations,
  isGenerationSimulations,
  normalizeGenerationSimulations,
} from '../generation-simulations';

describe('generation simulations', () => {
  it('matches the backend values', () => {
    expect(Object.values(GenerationSimulations)).toEqual([
      'none',
      'all',
      'mixed',
    ]);
  });

  it('defaults to none', () => {
    expect(DEFAULT_GENERATION_SIMULATIONS).toBe(GenerationSimulations.NONE);
  });

  it('labels each choice as the picker shows it', () => {
    expect(GENERATION_SIMULATIONS_OPTIONS.map(o => o.label)).toEqual([
      'Written turns only',
      'With a simulation',
      'A mix',
    ]);
  });

  it('reads only known values', () => {
    expect(isGenerationSimulations('all')).toBe(true);
    expect(isGenerationSimulations('simulated')).toBe(false);
    expect(normalizeGenerationSimulations('bogus')).toBe('none');
    expect(normalizeGenerationSimulations('mixed')).toBe('mixed');
  });
});
