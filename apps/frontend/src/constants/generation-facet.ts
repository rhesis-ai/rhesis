import { FACET } from '@/utils/api-client/interfaces/test-spec';
import { FACET_LABELS } from '@/constants/test-facets';

/**
 * Which tests a generation request writes. Mirrors the backend `facet` field on
 * the generate endpoints (services, test_sets, OWASP): a test's own facet, or both.
 */
export const GenerationFacet = {
  SCRIPTED: FACET.SCRIPTED,
  SIMULATED: FACET.SIMULATED,
  BOTH: 'both',
} as const;

export type GenerationFacet =
  (typeof GenerationFacet)[keyof typeof GenerationFacet];

export const DEFAULT_GENERATION_FACET: GenerationFacet =
  GenerationFacet.SCRIPTED;

export const GENERATION_FACET_LABELS: Record<GenerationFacet, string> = {
  ...FACET_LABELS,
  [GenerationFacet.BOTH]: 'Both',
};

export const GENERATION_FACET_DESCRIPTIONS: Record<GenerationFacet, string> = {
  [GenerationFacet.SCRIPTED]:
    'Messages you write to your application, usually one, each with the response you expect back.',
  [GenerationFacet.SIMULATED]:
    'A goal that a simulated user works toward over several turns.',
  [GenerationFacet.BOTH]: 'A mix of scripted and simulated tests.',
};

/** Options in display order, for toggles and selects. */
export const GENERATION_FACET_OPTIONS: {
  value: GenerationFacet;
  label: string;
}[] = Object.values(GenerationFacet).map(value => ({
  value,
  label: GENERATION_FACET_LABELS[value],
}));

export function isGenerationFacet(value: unknown): value is GenerationFacet {
  return (
    typeof value === 'string' &&
    (Object.values(GenerationFacet) as string[]).includes(value)
  );
}

export function normalizeGenerationFacet(
  value: string | null | undefined
): GenerationFacet {
  return isGenerationFacet(value) ? value : DEFAULT_GENERATION_FACET;
}

/** sessionStorage key for the generation wizard's choice. */
export const GENERATION_FACET_STORAGE_KEY = 'generationFacet';
