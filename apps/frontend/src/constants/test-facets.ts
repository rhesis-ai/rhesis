import { FACET, type Facet } from '@/utils/api-client/interfaces/test-spec';

/** How a test runs, as the UI names it: no simulation, or a simulated user carries on. */
export const FACET_LABELS: Record<Facet, string> = {
  [FACET.SCRIPTED]: 'Scripted',
  [FACET.SIMULATED]: 'Simulated',
};

/** Filter and pill options for the facet. */
export const FACET_OPTIONS: { label: string; value: Facet }[] = [
  { label: FACET_LABELS[FACET.SCRIPTED], value: FACET.SCRIPTED },
  { label: FACET_LABELS[FACET.SIMULATED], value: FACET.SIMULATED },
];
