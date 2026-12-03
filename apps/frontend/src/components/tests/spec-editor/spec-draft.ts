import type {
  Expect,
  Simulation,
  TestMetric,
  TestSpec,
  Turn,
} from '@/utils/api-client/interfaces/test-spec';
import { DEFAULT_MAX_TURNS } from '@/utils/api-client/interfaces/test-spec';
import {
  type DraftList,
  draftIsValid,
  draftList,
  draftSignature,
  listCalls,
} from '@/components/tests/spec-editor/expected-tool-calls-draft';
import { emptyTurn, isGiven, repinMetrics } from '@/utils/test-spec';

/** One turn as the editor holds it: a stable key, and tool calls as editable text. */
export interface TurnDraft {
  key: string;
  turn: Turn;
  calls: DraftList;
}

/** The editor's copy of a test's shape. */
export interface SpecDraft {
  turns: TurnDraft[];
  /** Kept while the switch is off, so turning it back on restores what was typed. */
  simulation: Simulation;
  simulate: boolean;
  expect: Expect;
  /** The whole conversation's tool calls. */
  calls: DraftList;
  metrics: TestMetric[];
}

let lastKey = 0;
function nextKey(): string {
  lastKey += 1;
  return `turn-${lastKey}`;
}

export function turnDraft(turn: Turn = emptyTurn()): TurnDraft {
  return {
    key: nextKey(),
    turn,
    calls: draftList(turn.expect?.tool_calls ?? null),
  };
}

export function specDraft(spec: TestSpec): SpecDraft {
  return {
    turns: spec.turns.map(turn => turnDraft(turn)),
    simulation: spec.simulation ?? { max_turns: DEFAULT_MAX_TURNS },
    simulate: !!spec.simulation,
    expect: spec.expect,
    calls: draftList(spec.expect.tool_calls ?? null),
    metrics: spec.metrics,
  };
}

export function specOfDraft(draft: SpecDraft): TestSpec {
  return {
    turns: draft.turns.map(({ turn, calls }) => ({
      ...turn,
      expect: isGiven(turn)
        ? {}
        : { ...turn.expect, tool_calls: listCalls(calls) },
    })),
    simulation: draft.simulate ? draft.simulation : null,
    expect: { ...draft.expect, tool_calls: listCalls(draft.calls) },
    metrics: draft.metrics,
  };
}

/** Every tool-call list the draft saves parses. */
export function callsAreValid(draft: SpecDraft): boolean {
  const lists = [
    draft.calls,
    ...draft.turns.filter(t => !isGiven(t.turn)).map(t => t.calls),
  ];
  return draftIsValid(lists);
}

/** What the draft saves, compared to tell whether it changed. Unparsed calls count as typed. */
export function draftKey(draft: SpecDraft): string {
  const lists = [draft.calls, ...draft.turns.map(t => t.calls)];
  return JSON.stringify({
    spec: specOfDraft({
      ...draft,
      calls: draftList(null),
      turns: draft.turns.map(t => ({ ...t, calls: draftList(null) })),
    }),
    calls: draftSignature(lists),
  });
}

/** `turns` with the turn at `from` moved to `to`, and the metrics pinned to turns following. */
export function moveTurn(
  draft: SpecDraft,
  from: number,
  to: number
): SpecDraft {
  if (to < 0 || to >= draft.turns.length) return draft;
  const order = draft.turns.map((_, i) => i);
  const [moved] = order.splice(from, 1);
  order.splice(to, 0, moved);
  const moves = draft.turns.map((_, old) => order.indexOf(old));
  return {
    ...draft,
    turns: order.map(i => draft.turns[i]),
    metrics: repinMetrics(draft.metrics, moves),
  };
}

/** The draft without the turn at `index`, and without the metrics pinned to it. */
export function removeTurn(draft: SpecDraft, index: number): SpecDraft {
  const moves = draft.turns.map((_, old) =>
    old === index ? null : old > index ? old - 1 : old
  );
  return {
    ...draft,
    turns: draft.turns.filter((_, i) => i !== index),
    metrics: repinMetrics(draft.metrics, moves),
  };
}
