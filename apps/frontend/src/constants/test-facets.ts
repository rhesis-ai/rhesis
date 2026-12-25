/**
 * The one distinction between tests the UI shows: whether a test has a simulation. Filters
 * offer "Simulation: has / has not"; the API filters on `has_simulation`.
 */

/** The OData field for whether a test has a simulation. */
export const HAS_SIMULATION_FIELD = 'has_simulation';

export const SIMULATION_FILTER = {
  HAS: 'has',
  HAS_NOT: 'has_not',
} as const;
export type SimulationFilter =
  (typeof SIMULATION_FILTER)[keyof typeof SIMULATION_FILTER];

export const SIMULATION_FILTER_TITLE = 'Simulation';

export const SIMULATION_FILTER_OPTIONS: {
  label: string;
  value: SimulationFilter;
}[] = [
  { label: 'Has', value: SIMULATION_FILTER.HAS },
  { label: 'Has not', value: SIMULATION_FILTER.HAS_NOT },
];

export function isSimulationFilter(value: unknown): value is SimulationFilter {
  return value === SIMULATION_FILTER.HAS || value === SIMULATION_FILTER.HAS_NOT;
}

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

/** A count of user messages sent, as filters show it. */
export const messageCountLabel = (count: number): string =>
  count === 0
    ? 'No written messages'
    : `${count} message${count === 1 ? '' : 's'}`;

/** Distinct message counts, ascending. */
export const sortedMessageCounts = (counts: Iterable<number>): number[] =>
  [...new Set(counts)].sort((a, b) => a - b);
