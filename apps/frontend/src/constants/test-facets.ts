import {
  FACET,
  type Facet,
  type TestSpec,
} from '@/utils/api-client/interfaces/test-spec';
import { facetOf } from '@/utils/test-spec';

/** How a test runs, as the UI names it: no simulation, or a simulated user carries on. */
export const FACET_LABELS: Record<Facet, string> = {
  [FACET.SCRIPTED]: 'Scripted',
  [FACET.SIMULATED]: 'Simulated',
};

export const facetLabel = (spec: Pick<TestSpec, 'simulation'>): string =>
  FACET_LABELS[facetOf(spec)];

export const FACET_OPTIONS: { label: string; value: Facet }[] = Object.values(
  FACET
).map(value => ({ label: FACET_LABELS[value], value }));

export const FACET_PILL_TABS: { label: string; value: string }[] = [
  { label: 'All', value: 'all' },
  ...FACET_OPTIONS,
];

// TODO(unified-tests): the tests API adds this column; a turn-count filter needs one too.
export const SIMULATE_COLUMN = 'simulate';

/** The OData clause for a facet, or none for "all". */
export function facetClause(facet: string): string | undefined {
  if (facet === FACET.SIMULATED) return `${SIMULATE_COLUMN} eq true`;
  if (facet === FACET.SCRIPTED) return `${SIMULATE_COLUMN} eq false`;
  return undefined;
}
