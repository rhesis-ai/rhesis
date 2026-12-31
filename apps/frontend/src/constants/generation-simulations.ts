/**
 * What to generate: scripted tests, where the user's side is written in advance, or
 * simulated ones, where Penelope plays the user. Sent as the backend's `simulations`.
 */
export const GenerationSimulations = {
  NONE: 'none',
  ALL: 'all',
} as const;

export type GenerationSimulations =
  (typeof GenerationSimulations)[keyof typeof GenerationSimulations];

export const DEFAULT_GENERATION_SIMULATIONS: GenerationSimulations =
  GenerationSimulations.NONE;

export const GENERATION_SIMULATIONS_LABELS: Record<
  GenerationSimulations,
  string
> = {
  [GenerationSimulations.NONE]: 'Scripted tests',
  [GenerationSimulations.ALL]: 'Simulated tests',
};

export const GENERATION_SIMULATIONS_DESCRIPTIONS: Record<
  GenerationSimulations,
  string
> = {
  [GenerationSimulations.NONE]:
    'What the user says is written in advance, with the response you expect. Usually one turn, more when a test needs it. Same every run.',
  [GenerationSimulations.ALL]:
    'Penelope plays the user and works toward a goal. Each test gets its own turn limit, which you can change later. Changes from run to run.',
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

/** The tests an Architect plan asks for. Its plans can mix both kinds in one set. */
export function plannedTestsLabel(value: string | null | undefined): string {
  return value === 'mixed'
    ? 'scripted and simulated tests'
    : GENERATION_SIMULATIONS_LABELS[
        normalizeGenerationSimulations(value)
      ].toLowerCase();
}

/** sessionStorage key for the generation wizard's choice. */
export const GENERATION_SIMULATIONS_STORAGE_KEY = 'generationSimulations';
