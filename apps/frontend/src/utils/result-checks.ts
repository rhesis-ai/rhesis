import type {
  CriterionEvaluation,
  GoalEvaluation,
  MetricResult,
  TestResultDetail,
  UnitResult,
} from '@/utils/api-client/interfaces/test-results';
import type {
  RelevantSpan,
  StoredMetricResult,
} from '@/utils/api-client/interfaces/metric-results';
import {
  RESULT_LEVEL,
  RESULT_VERDICT,
  resultVerdictOf,
  type ResultVerdict,
} from '@/constants/metric-results';
import { METRIC_TARGET } from '@/utils/metric-targets';
import {
  MetricsSource,
  getMetricsSourceLabel,
} from '@/utils/api-client/interfaces/run-config';
import { isGoalMetricName } from '@/utils/test-result-status';
import type { TestResultStatus } from '@/constants/outcomes';

/**
 * One pass/fail statement about a test result: a Goal Achievement criterion, or a whole
 * metric. Goal Achievement passes only when every criterion does, so counting criteria in
 * place of that metric never contradicts the result's status.
 */
export interface ResultCheck {
  key: string;
  label: string;
  /** null when the check could not reach a verdict. */
  passed: boolean | null;
  reason: string;
  kind?: CriterionEvaluation['kind'];
  relevantTurns: number[];
  /** The metric that produced the check, which is what annotations target. */
  metric: string;
  result?: MetricResult;
  /** Per-unit metrics: one row per span or turn the metric judged. */
  units?: UnitCheck[];
  /** The spans a judge reading the trace cited, the metric's own and its units'. */
  cited?: UnitCheck[];
}

/** One span or turn a per-unit metric judged. */
export interface UnitCheck {
  key: string;
  name: string;
  verdict: ResultVerdict;
  score?: number | string | null;
  reason?: string | null;
  measured?: unknown;
  expected?: unknown;
  spanId?: string;
  /** Absent on rows stored before units carried their trace. */
  traceId?: string;
  kind?: string;
  agent?: string;
  /** Turn units: the turn number, 1 for the first. */
  turn?: number;
  /**
   * A span a judge cited rather than judged. Without a trace id it sits in the result's own
   * trace, which the caller knows.
   */
  cited?: boolean;
}

/** A check whose metric had nothing to judge, such as a rule reading a value the trace lacks. */
export function isNotApplicable(check: ResultCheck): boolean {
  return check.result?.not_applicable === true;
}

/** How a check with no verdict is labelled. */
export function noVerdictLabel(check: ResultCheck): string {
  return isNotApplicable(check) ? 'Not applicable' : 'Not scored';
}

export interface ResultCheckGroup {
  key: 'test' | 'metrics';
  title: string;
  checks: ResultCheck[];
  /** The goal metric whose criteria the group lists, annotated from the group header. */
  metric?: string;
}

interface ResultCheckInput {
  metrics?: Record<string, MetricResult>;
  goalEvaluation?: GoalEvaluation;
  requirementName?: string;
  metricsSource?: MetricsSource | string;
  /** The test's own metrics, which belong with the goal under "This test". */
  ownMetricNames?: ReadonlySet<string>;
}

/**
 * The names a result's own test metrics are stored under: those in the test as it ran,
 * and any stored row of one of their ids under another name.
 */
export function ownMetricNamesOf(
  result: Pick<TestResultDetail, 'test_spec' | 'metric_results'>
): Set<string> {
  const own = result.test_spec?.metrics ?? [];
  const ids = new Set(own.map(m => m.id));
  return new Set([
    ...own.map(m => m.name),
    ...(result.metric_results ?? [])
      .filter(row => row.metric_id && ids.has(row.metric_id))
      .map(row => row.metric_name),
  ]);
}

const DEFAULT_GOAL_METRIC = 'Goal Achievement';

const verdictOf = (m: MetricResult): boolean | null =>
  !m.error && typeof m.is_successful === 'boolean' ? m.is_successful : null;

function goalChecks(
  name: string,
  result: MetricResult | undefined,
  goalEvaluation?: GoalEvaluation
): ResultCheck[] {
  // A re-score stores fresh criteria on the metric; goal_evaluation keeps the live run's.
  const criteria =
    result?.criteria_evaluations ?? goalEvaluation?.criteria_evaluations ?? [];
  if (criteria.length === 0) {
    return result ? [metricCheck(name, result)] : [];
  }
  // Must-do first, then must-not-do; the index keeps criteria with identical text apart.
  return criteria
    .map((c, i) => ({
      key: `${name}-${i}`,
      label: c.criterion,
      passed: c.met,
      reason: c.evidence,
      kind: c.kind,
      relevantTurns: c.relevant_turns ?? [],
      metric: name,
    }))
    .sort(
      (a, b) =>
        Number(a.kind === 'prohibited') - Number(b.kind === 'prohibited')
    );
}

/** A stored unit row as a check row. Turns are numbered from 1, as the conversation shows them. */
export function unitCheck(unit: UnitResult, index: number): UnitCheck {
  const turn = typeof unit.turn === 'number' ? unit.turn + 1 : undefined;
  return {
    key: `${unit.span_id ?? ''}-${index}`,
    name: unit.name || (turn ? `Turn ${turn}` : unit.span_id),
    verdict: resultVerdictOf(unit.is_successful, unit.not_applicable),
    score: unit.score,
    reason: unit.reason,
    measured: unit.measured,
    expected: unit.expected,
    spanId: unit.span_id,
    traceId: unit.trace_id,
    kind: unit.kind,
    agent: unit.agent,
    turn,
  };
}

/** "[4] lookup_order": a cited span as the judge read it. */
export function citedSpanLabel(span: RelevantSpan): string {
  return `[${span.index}] ${span.name || span.kind || 'span'}`;
}

const citedKey = (index: number, traceId?: string) =>
  `cited-${traceId ?? ''}-${index}`;

function citedCheck(span: RelevantSpan, traceId?: string): UnitCheck {
  return {
    key: citedKey(span.index, traceId),
    name: citedSpanLabel(span),
    verdict: RESULT_VERDICT.INCONCLUSIVE,
    spanId: span.span_id ?? undefined,
    traceId,
    kind: span.kind ?? undefined,
    cited: true,
  };
}

/**
 * The spans a judge reading the trace cited: the metric's own citations, then each
 * unit's, each span once in the order first cited. Numbers are per trace, so a span is
 * keyed by its trace and number. Undefined when nothing was cited.
 */
export function citedSpans(result: MetricResult): UnitCheck[] | undefined {
  const cited = new Map<string, UnitCheck>();
  const add = (spans: RelevantSpan[] | undefined, traceId?: string) =>
    (spans ?? []).forEach(span => {
      const key = citedKey(span.index, traceId);
      if (!cited.has(key)) cited.set(key, citedCheck(span, traceId));
    });
  add(result.relevant_spans);
  (result.spans ?? []).forEach(unit => add(unit.relevant_spans, unit.trace_id));
  return cited.size > 0 ? [...cited.values()] : undefined;
}

/**
 * The checks with their metric-level citations placed in ``traceId``, the result's own
 * trace, so they can open there. Without one they stay plain text.
 */
export function withCitationTrace<T extends { checks: ResultCheck[] }>(
  groups: T[],
  traceId: string | null | undefined
): T[] {
  if (!traceId) return groups;
  return groups.map(group => ({
    ...group,
    checks: group.checks.map(check =>
      check.cited
        ? {
            ...check,
            cited: check.cited.map(span =>
              span.traceId ? span : { ...span, traceId }
            ),
          }
        : check
    ),
  }));
}

function unitsOf(result: MetricResult): UnitCheck[] | undefined {
  return result.spans?.length ? result.spans.map(unitCheck) : undefined;
}

/** A per-turn metric's failed turns, so it points at them like a judge's relevant_turns. */
function failedTurns(units: UnitCheck[] | undefined): number[] {
  return (units ?? [])
    .filter(u => u.verdict === RESULT_VERDICT.FAIL && u.turn !== undefined)
    .map(u => u.turn as number);
}

function metricCheck(name: string, result: MetricResult): ResultCheck {
  const units = unitsOf(result);
  return {
    key: name,
    label: name,
    passed: verdictOf(result),
    reason: result.error || result.reason,
    relevantTurns: result.relevant_turns ?? failedTurns(units),
    metric: name,
    result,
    units,
    cited: citedSpans(result),
  };
}

/** A metric's results map as one check row each, in stored order. */
export function metricChecks(
  metrics: Record<string, MetricResult> | undefined
): ResultCheck[] {
  return Object.entries(metrics ?? {}).map(([name, result]) =>
    metricCheck(name, result)
  );
}

/**
 * "3 of 4 retrievals passed" for a per-unit check, from its stored `passed` and the units
 * that reached a verdict. Undefined for a check with no units.
 */
export function unitTally(check: ResultCheck): string | undefined {
  const units = check.units;
  if (!units?.length) return undefined;
  const decided = units.filter(
    u => u.verdict === RESULT_VERDICT.PASS || u.verdict === RESULT_VERDICT.FAIL
  ).length;
  const passed =
    check.result?.passed ??
    units.filter(u => u.verdict === RESULT_VERDICT.PASS).length;
  const label = check.result?.label || 'units';
  // Counted over every unit the target matched, so a capped check doesn't hide the rest.
  if (decided === 0) {
    const matched = Math.max(check.result?.matched ?? 0, units.length);
    return `${matched} ${label}, none could be judged`;
  }
  return `${passed} of ${decided} ${label} passed`;
}

/** "3 of 4 passed" over stored rows, or "None judged" when none reached a verdict. */
export function passedOfDecided(rows: { verdict: string }[]): string {
  const passed = rows.filter(r => r.verdict === RESULT_VERDICT.PASS).length;
  const decided =
    passed + rows.filter(r => r.verdict === RESULT_VERDICT.FAIL).length;
  return decided === 0 ? 'None judged' : `${passed} of ${decided} passed`;
}

function formatValue(value: unknown): string {
  if (typeof value === 'number') {
    return Number.isInteger(value) ? String(value) : value.toFixed(2);
  }
  if (typeof value === 'string') return value;
  return JSON.stringify(value);
}

/** "Measured 4.2 · expected 5" for a rule's result; undefined when it measured nothing. */
export function measuredText(
  measured: unknown,
  expected: unknown
): string | undefined {
  if (measured === undefined || measured === null) return undefined;
  const parts = [`Measured ${formatValue(measured)}`];
  if (expected !== undefined && expected !== null) {
    parts.push(`expected ${formatValue(expected)}`);
  }
  return parts.join(' · ');
}

/** A unit's or row's score as text, numbers to two places. */
export function scoreValueText(
  score: number | string | null | undefined
): string | undefined {
  if (typeof score === 'number') return score.toFixed(2);
  return score || undefined;
}

/** "Only the first 25 of 40 were judged", when the target matched more units than it judged. */
export function unitCapNote(check: ResultCheck): string | undefined {
  const judged = check.units?.length ?? 0;
  const matched = check.result?.matched;
  if (!judged || typeof matched !== 'number' || matched <= judged) {
    return undefined;
  }
  return `Only the first ${judged} of ${matched} were judged`;
}

function metricsGroupTitle(
  requirementName?: string,
  metricsSource?: MetricsSource | string
): string {
  const fromRequirement =
    !metricsSource || metricsSource === MetricsSource.REQUIREMENT;
  if (fromRequirement && requirementName) {
    return `Requirement: ${requirementName}`;
  }
  if (metricsSource === MetricsSource.EXECUTION_TIME) {
    return 'Metrics for this run';
  }
  if (metricsSource && !fromRequirement) {
    return getMetricsSourceLabel(metricsSource);
  }
  return 'Metrics';
}

/** A result's checks, grouped by where they come from: the test itself, or its metrics. */
export function buildResultChecks({
  metrics = {},
  goalEvaluation,
  requirementName,
  metricsSource,
  ownMetricNames: own,
}: ResultCheckInput): ResultCheckGroup[] {
  const entries = Object.entries(metrics);
  const goal = entries.find(([name]) => isGoalMetricName(name));
  const isOwn = ([name]: [string, MetricResult]) => !!own?.has(name);
  const testOwn = entries.filter(e => !isGoalMetricName(e[0]) && isOwn(e));
  const others = entries.filter(e => !isGoalMetricName(e[0]) && !isOwn(e));
  // A live run can carry goal_evaluation criteria without the metric entry.
  const [goalName, goalResult] =
    goal ??
    (goalEvaluation?.criteria_evaluations?.length
      ? [DEFAULT_GOAL_METRIC, undefined]
      : []);

  const groups: ResultCheckGroup[] = [];
  if (goalName || testOwn.length > 0) {
    groups.push({
      key: 'test',
      title: 'This test',
      checks: [
        ...(goalName ? goalChecks(goalName, goalResult, goalEvaluation) : []),
        ...testOwn.map(([name, result]) => metricCheck(name, result)),
      ],
      metric: goalName,
    });
  }
  if (others.length > 0) {
    groups.push({
      key: 'metrics',
      title: metricsGroupTitle(requirementName, metricsSource),
      checks: others.map(([name, result]) => metricCheck(name, result)),
    });
  }
  return groups;
}

/** Checks with a verdict, and how many of them passed. */
export function countChecks(checks: ResultCheck[]): {
  passed: number;
  total: number;
} {
  const scored = checks.filter(c => c.passed !== null);
  return {
    passed: scored.filter(c => c.passed).length,
    total: scored.length,
  };
}

/**
 * The status the checks add up to, for views that have no result status of their own. It
 * counts the same scored checks as checksSummary, so the two never disagree.
 */
export function checksStatus(
  groups: ResultCheckGroup[]
): TestResultStatus | undefined {
  const checks = groups.flatMap(g => g.checks);
  if (checks.length === 0) return undefined;
  const { passed, total } = countChecks(checks);
  if (passed < total) return 'Fail';
  return total > 0 ? 'Pass' : 'Inconclusive';
}

export function checksSummary(groups: ResultCheckGroup[]): string {
  const { passed, total } = countChecks(groups.flatMap(g => g.checks));
  if (total === 0) return 'None judged';
  return `${passed} of ${total} ${total === 1 ? 'check' : 'checks'} passed`;
}

/**
 * "Turn 2" or "Turns 1, 3". Undefined when the check cites no turn, or every turn, since
 * pointing at all of them says nothing about where to look.
 */
export function turnScopeLabel(
  turns: number[],
  turnCount?: number
): string | undefined {
  const unique = [...new Set(turns)].sort((a, b) => a - b);
  if (unique.length === 0) return undefined;
  if (turnCount && turnCount > 1 && unique.length >= turnCount) {
    return undefined;
  }
  return unique.length === 1
    ? `Turn ${unique[0]}`
    : `Turns ${unique.join(', ')}`;
}

/** The turns a check cites, in order, for its "See turn N" links. */
export function citedTurns(check: ResultCheck, turnCount?: number): number[] {
  const unique = [...new Set(check.relevantTurns)].sort((a, b) => a - b);
  if (turnCount && turnCount > 1 && unique.length >= turnCount) return [];
  return unique;
}

/** Per-turn checks by turn number (1 for the first), the only checks that colour a turn. */
export type TurnChecks = Map<number, ResultCheck[]>;

function addTurnCheck(byTurn: TurnChecks, turn: number, check: ResultCheck) {
  byTurn.set(turn, [...(byTurn.get(turn) ?? []), check]);
}

function unitTurnCheck(
  metric: string,
  turn: number,
  verdict: ResultVerdict,
  reason: string | null | undefined
): ResultCheck {
  return {
    key: `${metric}-turn-${turn}`,
    label: metric,
    passed:
      verdict === RESULT_VERDICT.PASS
        ? true
        : verdict === RESULT_VERDICT.FAIL
          ? false
          : null,
    reason: reason ?? '',
    relevantTurns: [turn],
    metric,
    // Keeps "Not applicable" apart from "Not scored" on the turn's row.
    result:
      verdict === RESULT_VERDICT.NOT_APPLICABLE
        ? ({ not_applicable: true } as MetricResult)
        : undefined,
  };
}

/** Turn unit rows of `turn` metrics, by metric name. */
function turnRowsByMetric(
  rows: StoredMetricResult[]
): Map<string, StoredMetricResult[]> {
  const byMetric = new Map<string, StoredMetricResult[]>();
  for (const row of rows) {
    if (
      row.level !== RESULT_LEVEL.UNIT ||
      row.target !== METRIC_TARGET.TURN ||
      typeof row.unit_index !== 'number'
    ) {
      continue;
    }
    byMetric.set(row.metric_name, [
      ...(byMetric.get(row.metric_name) ?? []),
      row,
    ]);
  }
  return byMetric;
}

/**
 * Metrics a reviewer overrode as a whole, with the verdict they set: from the results map's
 * override markers, else from the stored metric rows.
 */
function overriddenMetrics(
  metrics: Record<string, MetricResult> | undefined,
  rows: StoredMetricResult[]
): Map<string, boolean> {
  const overridden = new Map<string, boolean>();
  for (const row of rows) {
    if (
      row.level === RESULT_LEVEL.METRIC &&
      row.has_override &&
      typeof row.is_successful === 'boolean'
    ) {
      overridden.set(row.metric_name, row.is_successful);
    }
  }
  for (const [name, result] of Object.entries(metrics ?? {})) {
    if (result?.override && typeof result.is_successful === 'boolean') {
      overridden.set(name, result.is_successful);
    }
  }
  return overridden;
}

/** Whether a turn metric's stored units say which turn each judged. */
function unitsKnowTheirTurn(result: MetricResult): boolean {
  return (result.spans ?? []).every(unit => typeof unit.turn === 'number');
}

/**
 * One turn metric's checks, by turn. Units that don't say which turn they judged (stored
 * before units carried it) aren't numbered by position, since a `where` filter can skip
 * turns: the metric then counts on the turns it cites, as results did before.
 */
function metricTurnChecks(
  name: string,
  result: MetricResult | undefined,
  rows: StoredMetricResult[],
  sentTurns?: number[]
): [number, ResultCheck][] {
  if (result && !unitsKnowTheirTurn(result)) {
    const check = metricCheck(name, result);
    return (result.relevant_turns ?? []).map(turn => [turn, check]);
  }
  if (rows.length > 0) {
    return rows.map(row => {
      const turn = (row.unit_index as number) + 1;
      return [turn, unitTurnCheck(name, turn, row.verdict, row.reason)];
    });
  }
  if (!result) return [];
  if (!result.spans?.length) {
    // One sent turn stores a turn metric's own result, with no units.
    return sentTurns?.length === 1
      ? [[sentTurns[0], metricCheck(name, result)]]
      : [];
  }
  return result.spans.map(unit => {
    const turn = (unit.turn as number) + 1;
    return [
      turn,
      unitTurnCheck(
        name,
        turn,
        resultVerdictOf(unit.is_successful, unit.not_applicable),
        unit.reason
      ),
    ];
  });
}

/**
 * A turn check under a reviewer's verdict on its whole metric. A pass clears the turns the
 * metric failed; a fail leaves every turn as it was judged, so only the turns that really
 * failed are red and the conversation's summary carries the override.
 */
function withOverride(check: ResultCheck, passed: boolean): ResultCheck {
  if (!passed || check.passed !== false) return check;
  return {
    ...check,
    passed: true,
    result: {
      ...check.result,
      override: { original_value: false },
    } as MetricResult,
  };
}

/**
 * A conversation's per-turn checks, by turn: each judged turn of a `turn` metric, from the
 * stored rows when there are any, else from the results map. A metric a reviewer passed as
 * a whole no longer fails any turn.
 */
export function buildTurnChecks({
  metrics,
  metricResults,
  sentTurns,
}: {
  metrics?: Record<string, MetricResult>;
  metricResults?: StoredMetricResult[];
  /** The sent turns' numbers; a metric judged on the only one is placed on it. */
  sentTurns?: number[];
}): TurnChecks {
  const rows = metricResults ?? [];
  const rowsByMetric = turnRowsByMetric(rows);
  const names = new Set([
    ...rowsByMetric.keys(),
    ...Object.entries(metrics ?? {})
      .filter(([, result]) => result?.target === METRIC_TARGET.TURN)
      .map(([name]) => name),
  ]);
  const overridden = overriddenMetrics(metrics, rows);
  const byTurn: TurnChecks = new Map();
  for (const name of names) {
    const override = overridden.get(name);
    for (const [turn, check] of metricTurnChecks(
      name,
      metrics?.[name],
      rowsByMetric.get(name) ?? [],
      sentTurns
    )) {
      addTurnCheck(
        byTurn,
        turn,
        override === undefined ? check : withOverride(check, override)
      );
    }
  }
  return byTurn;
}

/** A turn's checks as one group, for the turn's findings; empty when nothing judged it. */
export function checksForTurn(
  byTurn: TurnChecks,
  turn: number
): ResultCheckGroup[] {
  const checks = byTurn.get(turn) ?? [];
  return checks.length > 0
    ? [{ key: 'metrics', title: `Turn ${turn}`, checks }]
    : [];
}

/**
 * A turn's colour, from the checks about that turn only. Conversation checks and goal
 * criteria decide the conversation and never colour a turn (#3022).
 */
export function turnVerdict(
  byTurn: TurnChecks,
  turn: number
): 'Pass' | 'Fail' | undefined {
  const { passed, total } = countChecks(byTurn.get(turn) ?? []);
  if (total === 0) return undefined;
  return passed < total ? 'Fail' : 'Pass';
}
