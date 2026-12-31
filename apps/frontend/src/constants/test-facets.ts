/**
 * The one distinction between tests the UI shows: a simulated test has a simulation, a
 * scripted one doesn't. The API filters on `has_simulation`.
 */

/** The OData field for whether a test has a simulation. */
export const HAS_SIMULATION_FIELD = 'has_simulation';

export const SIMULATION_FILTER = {
  HAS: 'has',
  HAS_NOT: 'has_not',
} as const;
export type SimulationFilter =
  (typeof SIMULATION_FILTER)[keyof typeof SIMULATION_FILTER];

export const SIMULATION_FILTER_TITLE = 'Tests';

export const SCRIPTED_LABEL = 'Scripted';
export const SIMULATED_LABEL = 'Simulated';

export const SIMULATION_FILTER_OPTIONS: {
  label: string;
  value: SimulationFilter;
}[] = [
  { label: SCRIPTED_LABEL, value: SIMULATION_FILTER.HAS_NOT },
  { label: SIMULATED_LABEL, value: SIMULATION_FILTER.HAS },
];

/** The `has_simulation` value a filter asks for, or undefined for either. */
export function simulationFilterValue(filter: string): boolean | undefined {
  if (filter === SIMULATION_FILTER.HAS) return true;
  if (filter === SIMULATION_FILTER.HAS_NOT) return false;
  return undefined;
}

/** The OData clause for a simulation filter, or none for either. */
export function simulationClause(filter: string): string | undefined {
  const value = simulationFilterValue(filter);
  return value === undefined
    ? undefined
    : `${HAS_SIMULATION_FIELD} eq ${value}`;
}

/** A count of the turns a test sends, as filters show it. */
export const turnCountLabel = (count: number): string =>
  count === 0 ? 'No scripted turns' : `${count} turn${count === 1 ? '' : 's'}`;

/** Distinct turn counts, ascending. */
export const sortedTurnCounts = (counts: Iterable<number>): number[] =>
  [...new Set(counts)].sort((a, b) => a - b);
