/**
 * Rules and helpers for a test's shape, mirroring `rhesis.sdk.spec.models`. The backend
 * validates every save with the SDK; these let the editor say what's wrong before it saves.
 */

import type { MetricTarget } from '@/utils/api-client/interfaces/metric';
import {
  FACET,
  TEST_ONLY_EXPECT,
  MAX_GOAL_LENGTH,
  MAX_GUIDANCE_LENGTH,
  MAX_SCENARIO_LENGTH,
  MAX_TURNS,
  TURN_ATTRIBUTE,
  type Expect,
  type Facet,
  type Simulation,
  type TestMetric,
  type TestSpec,
  type Turn,
} from '@/utils/api-client/interfaces/test-spec';
import { METRIC_TARGET, CONDITION_OP } from '@/utils/metric-targets';

export function isGiven(turn: Turn): boolean {
  return turn.reply !== null && turn.reply !== undefined;
}

export function facetOf(spec: Pick<TestSpec, 'simulation'>): Facet {
  return spec.simulation ? FACET.SIMULATED : FACET.SCRIPTED;
}

/** Written turns the test sends: given history and a simulated user's turns don't count. */
export function writtenTurnCount(spec: Pick<TestSpec, 'turns'>): number {
  return spec.turns.filter(turn => !isGiven(turn)).length;
}

function blank(text: string | null | undefined): boolean {
  return !text || !text.trim();
}

// As the SDK reads it: blank text is no value.
function said(expect: Expect | undefined): string[] {
  if (!expect) return [];
  return (Object.keys(expect) as (keyof Expect)[]).filter(key => {
    const value = expect[key];
    return typeof value === 'string' ? !blank(value) : value != null;
  });
}

function tooLong(
  field: string,
  text: string | null | undefined,
  max: number
): string[] {
  return (text?.trim().length ?? 0) > max
    ? [`${field}: at most ${max} characters`]
    : [];
}

function simulationProblems(
  simulation: Simulation | null | undefined
): string[] {
  if (!simulation) return [];
  const { min_turns: min, max_turns: max } = simulation;
  const problems = [
    ...tooLong(
      'simulation.instructions',
      simulation.instructions,
      MAX_GUIDANCE_LENGTH
    ),
    ...tooLong('simulation.scenario', simulation.scenario, MAX_SCENARIO_LENGTH),
  ];
  const outOfRange = (n: number | null | undefined) =>
    n != null && (n < 1 || n > MAX_TURNS);
  if (outOfRange(min) || outOfRange(max)) {
    problems.push(`simulation: turn limits run from 1 to ${MAX_TURNS}`);
  } else if (min != null && max != null && min > max) {
    problems.push('simulation.min_turns cannot be above simulation.max_turns');
  }
  return problems;
}

function turnProblems(index: number, turn: Turn): string[] {
  const where = `turns[${index}]`;
  const problems: string[] = [];
  if (blank(turn.input))
    problems.push(`${where}.input: write what the user says`);
  const fields = said(turn.expect);
  const misplaced = fields.filter(field =>
    (TEST_ONLY_EXPECT as readonly string[]).includes(field)
  );
  if (misplaced.length) {
    problems.push(
      `${where}.expect: ${misplaced.sort().join(', ')} belong on the test's expect, not a turn's`
    );
  }
  if (isGiven(turn) && fields.length) {
    problems.push(
      `${where}: a turn with a reply is given history and expects nothing`
    );
  }
  return problems;
}

function fileProblems(turns: Turn[]): string[] {
  const seen = new Map<string, number>();
  const problems: string[] = [];
  turns.forEach((turn, index) => {
    for (const fileId of turn.files ?? []) {
      const first = seen.get(fileId);
      if (first !== undefined) {
        problems.push(
          `turns[${index}].files: file ${fileId} is already on turns[${first}]`
        );
      } else {
        seen.set(fileId, index);
      }
    }
  });
  return problems;
}

function metricProblems(metrics: TestMetric[]): string[] {
  const problems: string[] = [];
  const ids = metrics.map(metric => metric.id);
  const names = metrics.map(metric => metric.name.trim().toLowerCase());
  if (new Set(ids).size !== ids.length) {
    problems.push('metrics: two metrics share an id');
  }
  if (new Set(names).size !== names.length) {
    problems.push('metrics: two metrics share a name');
  }
  return problems;
}

/** What the test asks, as the tests API names it: a scripted test's first input, a simulation's goal. */
export function askOf(
  spec: Pick<TestSpec, 'turns' | 'simulation' | 'expect'>
): string {
  const first = spec.turns[0]?.input;
  const goal = spec.expect.goal;
  return (spec.simulation ? goal || first : first || goal) || '';
}

/** One written turn that is sent, and nothing more: the result reads as a single question and reply. */
export function isSingleExchange(
  spec: Pick<TestSpec, 'turns' | 'simulation'>
): boolean {
  return (
    !spec.simulation && spec.turns.length <= 1 && !spec.turns.some(isGiven)
  );
}

/** Every rule `spec` breaks, worded as the SDK words them. */
export function specProblems(spec: TestSpec): string[] {
  const problems: string[] = [];
  if (!spec.turns.length && !spec.simulation) {
    problems.push('turns: a test needs at least one turn, or a simulation');
  }
  if (spec.simulation && blank(spec.expect.goal)) {
    problems.push('expect.goal: a simulation needs a goal');
  }
  if (!blank(spec.expect.response)) {
    problems.push('expect.response: an expected response belongs on a turn');
  }
  if (spec.turns.length > MAX_TURNS) {
    problems.push(`turns: at most ${MAX_TURNS}`);
  }
  problems.push(
    ...tooLong('expect.goal', spec.expect.goal, MAX_GOAL_LENGTH),
    ...tooLong(
      'expect.restrictions',
      spec.expect.restrictions,
      MAX_GUIDANCE_LENGTH
    ),
    ...simulationProblems(spec.simulation)
  );
  spec.turns.forEach((turn, index) =>
    problems.push(...turnProblems(index, turn))
  );
  problems.push(...fileProblems(spec.turns));
  problems.push(...metricProblems(spec.metrics));
  return problems;
}

export function emptyTurn(): Turn {
  return { input: '', files: [], expect: {} };
}

/** A turn metric's target: per turn, only the turn at `index` (0 for the first). */
export function turnTarget(index: number): MetricTarget {
  return {
    on: METRIC_TARGET.TURN,
    where: [{ field: TURN_ATTRIBUTE.INDEX, op: CONDITION_OP.EQ, value: index }],
    aggregate: 'all',
  };
}

/** The turn a metric is pinned to by `rhesis.turn.index == i`, or null when it isn't. */
export function pinnedTurn(metric: Pick<TestMetric, 'target'>): number | null {
  const condition = metric.target?.where?.find(
    c => c.field === TURN_ATTRIBUTE.INDEX && c.op === CONDITION_OP.EQ
  );
  return typeof condition?.value === 'number' ? condition.value : null;
}

/** `metrics` with every pin to a turn moved as `turns` moved: `moves[old] = new`, null when removed. */
export function repinMetrics(
  metrics: TestMetric[],
  moves: (number | null)[]
): TestMetric[] {
  return metrics.flatMap(metric => {
    const turn = pinnedTurn(metric);
    if (turn === null || !metric.target) return [metric];
    const next = moves[turn];
    if (next === null || next === undefined) return [];
    if (next === turn) return [metric];
    return [
      {
        ...metric,
        target: {
          ...metric.target,
          where: (metric.target.where ?? []).map(c =>
            c.field === TURN_ATTRIBUTE.INDEX && c.op === CONDITION_OP.EQ
              ? { ...c, value: next }
              : c
          ),
        },
      },
    ];
  });
}

function text(value: string | null | undefined): string | null {
  return blank(value) ? null : (value as string).trim();
}

function cleanExpect(expect: Expect | undefined, onTurn: boolean): Expect {
  const next: Expect = {};
  const response = onTurn ? text(expect?.response) : null;
  if (response) next.response = response;
  if (expect?.tool_calls) next.tool_calls = expect.tool_calls;
  if (!onTurn) {
    const goal = text(expect?.goal);
    const restrictions = text(expect?.restrictions);
    if (goal) next.goal = goal;
    if (restrictions) next.restrictions = restrictions;
    if (expect?.contract) next.contract = expect.contract;
  }
  return next;
}

function cleanSimulation(simulation: Simulation): Simulation {
  return {
    instructions: text(simulation.instructions),
    scenario: text(simulation.scenario),
    min_turns: simulation.min_turns ?? null,
    max_turns: simulation.max_turns,
  };
}

/** The spec as it is saved: text trimmed, blank text dropped, nothing on a given turn's expect. */
export function cleanSpec(spec: TestSpec): TestSpec {
  return {
    turns: spec.turns.map(turn => ({
      input: turn.input.trim(),
      files: turn.files ?? [],
      ...(isGiven(turn) ? { reply: (turn.reply ?? '').trim() } : {}),
      expect: isGiven(turn) ? {} : cleanExpect(turn.expect, true),
    })),
    simulation: spec.simulation ? cleanSimulation(spec.simulation) : null,
    expect: cleanExpect(spec.expect, false),
    metrics: spec.metrics,
  };
}
