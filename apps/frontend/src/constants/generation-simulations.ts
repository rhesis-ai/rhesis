/**
 * Which generated tests get a simulation. Mirrors the backend `simulations` field on the
 * generate endpoints (services, test_sets, OWASP) and the SDK's `Simulations`.
 */
export const GenerationSimulations = {
  NONE: 'none',
  ALL: 'all',
  MIXED: 'mixed',
} as const;

export type GenerationSimulations =
  (typeof GenerationSimulations)[keyof typeof GenerationSimulations];

export const DEFAULT_GENERATION_SIMULATIONS: GenerationSimulations =
  GenerationSimulations.NONE;

export const GENERATION_SIMULATIONS_LABELS: Record<
  GenerationSimulations,
  string
> = {
  [GenerationSimulations.NONE]: 'Messages only',
  [GenerationSimulations.ALL]: 'With a simulation',
  [GenerationSimulations.MIXED]: 'A mix',
};

export const GENERATION_SIMULATIONS_DESCRIPTIONS: Record<
  GenerationSimulations,
  string
> = {
  [GenerationSimulations.NONE]:
    'Messages you write to your application, usually one, each with the response you expect back.',
  [GenerationSimulations.ALL]:
    'A goal that Penelope works toward, playing the user over several messages.',
  [GenerationSimulations.MIXED]: 'Some tests with a simulation, some without.',
};

/** Options in display order, for toggles and selects. */
export const GENERATION_SIMULATIONS_OPTIONS: {
  value: GenerationSimulations;
  label: string;
}[] = Object.values(GenerationSimulations).map(value => ({
  value,
  label: GENERATION_SIMULATIONS_LABELS[value],
}));

export function isGenerationSimulations(
  value: unknown
): value is GenerationSimulations {
  return (
    typeof value === 'string' &&
    (Object.values(GenerationSimulations) as string[]).includes(value)
  );
}

export function normalizeGenerationSimulations(
  value: string | null | undefined
): GenerationSimulations {
  return isGenerationSimulations(value)
    ? value
    : DEFAULT_GENERATION_SIMULATIONS;
}

/** sessionStorage key for the generation wizard's choice. */
export const GENERATION_SIMULATIONS_STORAGE_KEY = 'generationSimulations';
