import { FACET, type Facet } from '@/utils/api-client/interfaces/test-spec';

/** How a test runs, as the UI names it: no simulation, or a simulated user carries on. */
export const FACET_LABELS: Record<Facet, string> = {
  [FACET.SCRIPTED]: 'Scripted',
  [FACET.SIMULATED]: 'Simulated',
};
