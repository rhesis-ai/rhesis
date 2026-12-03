import shapes from '../../../../../tests/fixtures/test_shapes.json';
import schema from '../../../../../tests/fixtures/test_spec.schema.json';
import type {
  Expect,
  Simulation,
  TestMetric,
  TestSpec,
  Turn,
} from '@/utils/api-client/interfaces/test-spec';
import {
  cleanSpec,
  facetOf,
  pinnedTurn,
  repinMetrics,
  specProblems,
  turnTarget,
} from '@/utils/test-spec';

const SHAPES = shapes as unknown as Record<string, TestSpec>;

// One key per field of each TS type; `satisfies` fails the build when a key is missing or extra.
const KEYS = {
  TestSpec: {
    turns: 1,
    simulation: 1,
    expect: 1,
    metrics: 1,
  } satisfies Record<keyof TestSpec, 1>,
  Turn: { input: 1, files: 1, reply: 1, expect: 1 } satisfies Record<
    keyof Turn,
    1
  >,
  Expect: {
    response: 1,
    tool_calls: 1,
    goal: 1,
    restrictions: 1,
    contract: 1,
  } satisfies Record<keyof Expect, 1>,
  Simulation: {
    instructions: 1,
    scenario: 1,
    min_turns: 1,
    max_turns: 1,
  } satisfies Record<keyof Simulation, 1>,
  TestMetric: {
    id: 1,
    name: 1,
    class_name: 1,
    backend: 1,
    description: 1,
    score_type: 1,
    metric_type: 1,
    explanation: 1,
    requires_ground_truth: 1,
    requires_context: 1,
    threshold: 1,
    threshold_operator: 1,
    min_score: 1,
    max_score: 1,
    categories: 1,
    passing_categories: 1,
    reference_score: 1,
    evaluation_prompt: 1,
    evaluation_steps: 1,
    reasoning: 1,
    evaluation_examples: 1,
    parameters: 1,
    target: 1,
  } satisfies Record<keyof TestMetric, 1>,
};

type SchemaDef = { properties: Record<string, unknown> };
const DEFS = (schema as unknown as { $defs: Record<string, SchemaDef> }).$defs;

describe('test spec types', () => {
  it.each(Object.entries(KEYS))(
    '%s has the SDK schema fields',
    (name, keys) => {
      const properties =
        name === 'TestSpec'
          ? (schema as unknown as SchemaDef).properties
          : DEFS[name].properties;
      expect(Object.keys(keys).sort()).toEqual(Object.keys(properties).sort());
    }
  );
});

describe('specProblems', () => {
  it.each(Object.keys(SHAPES))('accepts the %s fixture', name => {
    expect(specProblems(SHAPES[name])).toEqual([]);
  });

  it('needs a turn or a simulation', () => {
    expect(
      specProblems({ turns: [], simulation: null, expect: {}, metrics: [] })
    ).toEqual(['turns: a test needs at least one turn, or a simulation']);
  });

  it('needs a goal to simulate', () => {
    expect(
      specProblems({
        turns: [],
        simulation: { max_turns: 5 },
        expect: {},
        metrics: [],
      })
    ).toEqual(['expect.goal: a simulation needs a goal']);
  });

  it('refuses expectations on a given turn and test-only fields on a turn', () => {
    expect(
      specProblems({
        turns: [
          { input: 'Hi', reply: 'Hello', expect: { response: 'Hello' } },
          { input: 'Bye', expect: { goal: 'Leave' } },
        ],
        expect: {},
        metrics: [],
      })
    ).toEqual([
      'turns[0]: a turn with a reply is given history and expects nothing',
      "turns[1].expect: goal belong on the test's expect, not a turn's",
    ]);
  });

  it('refuses a file on two turns and a blank input', () => {
    expect(
      specProblems({
        turns: [
          { input: 'A', files: ['f1'] },
          { input: '  ', files: ['f1'] },
        ],
        expect: {},
        metrics: [],
      })
    ).toEqual([
      'turns[1].input: write what the user says',
      'turns[1].files: file f1 is already on turns[0]',
    ]);
  });

  it('reads blank text as no value, as the SDK does', () => {
    expect(
      specProblems({
        turns: [{ input: 'Hi', reply: 'Hello', expect: { response: '  ' } }],
        expect: {},
        metrics: [],
      })
    ).toEqual([]);
  });

  it('checks the simulation limits and text lengths', () => {
    expect(
      specProblems({
        turns: [],
        simulation: { min_turns: 8, max_turns: 4 },
        expect: { goal: 'x'.repeat(5001) },
        metrics: [],
      })
    ).toEqual([
      'expect.goal: at most 5000 characters',
      'simulation.min_turns cannot be above simulation.max_turns',
    ]);
  });

  it('refuses two metrics with one name', () => {
    const metric = { id: 'a', name: 'Polite', class_name: 'NumericJudge' };
    expect(
      specProblems({
        turns: [{ input: 'Hi' }],
        expect: {},
        metrics: [metric, { ...metric, id: 'b', name: 'polite ' }],
      })
    ).toEqual(['metrics: two metrics share a name']);
  });
});

describe('helpers', () => {
  it('derives the facet', () => {
    expect(facetOf(SHAPES.simulation_only)).toBe('simulated');
    expect(facetOf(SHAPES.script)).toBe('scripted');
  });

  it('pins a metric to a turn as the fixture does', () => {
    const fixture = SHAPES.metric_on_turn.metrics[0];
    expect(fixture.target).toEqual(turnTarget(1));
    expect(pinnedTurn(fixture)).toBe(1);
    expect(pinnedTurn({ target: { on: 'conversation' } })).toBeNull();
  });

  it('moves and drops turn pins with their turns', () => {
    const metrics = SHAPES.metric_on_turn.metrics;
    expect(repinMetrics(metrics, [1, 0]).map(pinnedTurn)).toEqual([0, 0]);
    expect(repinMetrics(metrics, [0, null])).toEqual([]);
  });

  it('cleans what it saves', () => {
    expect(
      cleanSpec({
        turns: [
          { input: ' Hi ', reply: ' Hello ', expect: { response: 'x' } },
          { input: 'Bye', expect: { response: '  ', tool_calls: [] } },
        ],
        simulation: null,
        expect: { goal: '  ', restrictions: ' None ' },
        metrics: [],
      })
    ).toEqual({
      turns: [
        { input: 'Hi', files: [], reply: 'Hello', expect: {} },
        { input: 'Bye', files: [], expect: { tool_calls: [] } },
      ],
      simulation: null,
      expect: { restrictions: 'None' },
      metrics: [],
    });
  });
});
