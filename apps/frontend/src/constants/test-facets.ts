import {
  FACET,
  type Facet,
  type TestSpec,
} from '@/utils/api-client/interfaces/test-spec';
import { facetOf } from '@/utils/test-spec';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';

/** How a test runs, as the UI names it: no simulation, or a simulated user carries on. */
export const FACET_LABELS: Record<Facet, string> = {
  [FACET.SCRIPTED]: 'Scripted',
  [FACET.SIMULATED]: 'Simulated',
};

export const facetLabel = (spec: Pick<TestSpec, 'simulation'>): string =>
  FACET_LABELS[facetOf(spec)];

/** A count of written turns sent, as filters show it. */
export const turnCountLabel = (count: number): string =>
  count === 0 ? SPEC_COPY.NO_WRITTEN_TURNS : SPEC_COPY.TURN_COUNT(count);

/** Distinct turn counts, ascending. */
export const sortedTurnCounts = (counts: Iterable<number>): number[] =>
  [...new Set(counts)].sort((a, b) => a - b);

/** How a test runs, as "Runs as" shows it: "Scripted, 2 turns" or "Simulated". */
export const runsAsLabel = (facet: Facet, sentTurns: number): string =>
  sentTurns
    ? `${FACET_LABELS[facet]}, ${SPEC_COPY.TURN_COUNT(sentTurns)}`
    : FACET_LABELS[facet];

export const FACET_OPTIONS: { label: string; value: Facet }[] = Object.values(
  FACET
).map(value => ({ label: FACET_LABELS[value], value }));

export const FACET_PILL_TABS: { label: string; value: string }[] = [
  { label: 'All', value: 'all' },
  ...FACET_OPTIONS,
];

/** The test column that says whether a test simulates. */
export const SIMULATE_COLUMN = 'simulate';

/** The OData clause for a facet, or none for "all". */
export function facetClause(facet: string): string | undefined {
  if (facet === FACET.SIMULATED) return `${SIMULATE_COLUMN} eq true`;
  if (facet === FACET.SCRIPTED) return `${SIMULATE_COLUMN} eq false`;
  return undefined;
}
