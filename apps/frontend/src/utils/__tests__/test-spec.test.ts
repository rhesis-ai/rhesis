import shapes from '../../../../../tests/fixtures/test_shapes.json';
import schema from '../../../../../tests/fixtures/test_spec.schema.json';
import outputSchema from '../../../../../tests/fixtures/test_output.schema.json';
import type {
  Expect,
  Message,
  ReplyExpect,
  Simulation,
  TestMetric,
  TestSpec,
} from '@/utils/api-client/interfaces/test-spec';
import {
  ERROR_KIND,
  STOP_REASON,
  type EndpointFailure,
  type OutputMessage,
  type RunError,
  type SentFile,
  type SimulationSummary,
  type TestOutput,
} from '@/utils/api-client/interfaces/test-results';
import {
  cleanSpec,
  hasSimulation,
  historyPlaces,
  pinnedPlace,
  replyTarget,
  sentMessageCount,
  specProblems,
} from '@/utils/test-spec';

const SHAPES = shapes as unknown as Record<string, TestSpec>;

// One key per field of each TS type; `satisfies` fails the build when a key is missing or extra.
const KEYS = {
  TestSpec: {
    messages: 1,
    simulation: 1,
    expect: 1,
    metrics: 1,
  } satisfies Record<keyof TestSpec, 1>,
  Message: { role: 1, content: 1, files: 1 } satisfies Record<keyof Message, 1>,
  Expect: { tool_calls: 1, replies: 1 } satisfies Record<keyof Expect, 1>,
  ReplyExpect: { response: 1, tool_calls: 1, retrievals: 1 } satisfies Record<
    keyof ReplyExpect,
    1
  >,
  Simulation: {
    goal: 1,
    restrictions: 1,
    scenario: 1,
    instructions: 1,
    contract: 1,
    min_messages: 1,
    max_messages: 1,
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

// The same for a result's stored output, against `test_output.schema.json`.
const OUTPUT_KEYS = {
  TestOutput: {
    messages: 1,
    stop_reason: 1,
    error: 1,
    trace_id: 1,
    trace_project_id: 1,
    conversation_id: 1,
    simulation: 1,
    version_info: 1,
  } satisfies Record<keyof TestOutput, 1>,
  OutputMessage: {
    role: 1,
    place: 1,
    source: 1,
    content: 1,
    files: 1,
    span_id: 1,
    context: 1,
    metadata: 1,
    tool_calls: 1,
    fields: 1,
    reasoning: 1,
    error: 1,
  } satisfies Record<keyof OutputMessage, 1>,
  RunError: {
    kind: 1,
    message: 1,
    place: 1,
    failure: 1,
  } satisfies Record<keyof RunError, 1>,
  EndpointFailure: {
    message: 1,
    error_type: 1,
    status_code: 1,
    reason: 1,
    response_content: 1,
    details: 1,
  } satisfies Record<keyof EndpointFailure, 1>,
  SentFile: { id: 1, filename: 1, content_type: 1 } satisfies Record<
    keyof SentFile,
    1
  >,
  SimulationSummary: { findings: 1, model: 1 } satisfies Record<
    keyof SimulationSummary,
    1
  >,
};

type SchemaDef = { properties: Record<string, unknown> };
type EnumDef = { enum: string[] };
type Schema = SchemaDef & { $defs: Record<string, SchemaDef & EnumDef> };
const SPEC_SCHEMA = schema as unknown as Schema;
const OUTPUT_SCHEMA = outputSchema as unknown as Schema;

function propertiesOf(source: Schema, root: string, name: string) {
  return name === root ? source.properties : source.$defs[name].properties;
}

describe('test spec types', () => {
  it.each(Object.entries(KEYS))(
    '%s has the SDK schema fields',
    (name, keys) => {
      const properties = propertiesOf(SPEC_SCHEMA, 'TestSpec', name);
      expect(Object.keys(keys).sort()).toEqual(Object.keys(properties).sort());
    }
  );
});

describe('test output types', () => {
  it.each(Object.entries(OUTPUT_KEYS))(
    '%s has the SDK schema fields',
    (name, keys) => {
      const properties = propertiesOf(OUTPUT_SCHEMA, 'TestOutput', name);
      expect(Object.keys(keys).sort()).toEqual(Object.keys(properties).sort());
    }
  );

  it.each([
    ['StopReason', STOP_REASON],
    ['ErrorKind', ERROR_KIND],
  ])('%s has the SDK enum values', (name, values) => {
    expect(Object.values(values).sort()).toEqual(
      [...OUTPUT_SCHEMA.$defs[name].enum].sort()
    );
  });
});

const user = (content: string, files: string[] = []): Message => ({
  role: 'user',
  content,
  files,
});
const assistant = (content: string): Message => ({
  role: 'assistant',
  content,
});

describe('specProblems', () => {
  it.each(Object.keys(SHAPES))('accepts the %s fixture', name => {
    expect(specProblems(SHAPES[name])).toEqual([]);
  });

  it('needs a message or a simulation', () => {
    expect(
      specProblems({ messages: [], simulation: null, expect: {}, metrics: [] })
    ).toEqual(['messages: a test needs at least one message, or a simulation']);
  });

  it('needs a goal to simulate', () => {
    expect(
      specProblems({
        messages: [],
        simulation: { max_messages: 5 },
        expect: {},
        metrics: [],
      })
    ).toEqual(['simulation.goal: a simulation needs a goal']);
  });

  it('checks the order of messages', () => {
    expect(
      specProblems({
        messages: [assistant('Hi'), assistant('Again')],
        expect: {},
        metrics: [],
      })
    ).toEqual([
      "messages[0]: the first message is the user's",
      'messages[1]: two assistant messages in a row',
      "messages: without a simulation the last message is the user's, so something is sent",
    ]);
  });

  it('lets a simulation follow a written reply', () => {
    expect(
      specProblems({
        messages: [user('Hi'), assistant('Hello')],
        simulation: { goal: 'Book a table', max_messages: 4 },
        expect: {},
        metrics: [],
      })
    ).toEqual([]);
  });

  it('refuses expectations on a history reply and too many replies', () => {
    expect(
      specProblems({
        messages: [user('Hi'), assistant('Hello'), user('Bye')],
        expect: { replies: [{ response: 'Hello' }, {}, {}] },
        metrics: [],
      })
    ).toEqual([
      'expect.replies: 3 items for 2 user messages',
      'expect.replies[0]: user message 0 is history, its reply is written',
    ]);
  });

  it('refuses a file on two messages and a blank user message', () => {
    expect(
      specProblems({
        messages: [user('A', ['f1']), user('  ', ['f1'])],
        expect: {},
        metrics: [],
      })
    ).toEqual([
      'messages[1].content: a user message says something',
      'messages[1].files: file f1 is already on messages[0]',
    ]);
  });

  it('reads blank text as no value, as the SDK does', () => {
    expect(
      specProblems({
        messages: [user('Hi'), assistant('Hello'), user('Ok')],
        expect: { replies: [{ response: '  ' }] },
        metrics: [],
      })
    ).toEqual([]);
  });

  it('checks the simulation limits and text lengths', () => {
    expect(
      specProblems({
        messages: [],
        simulation: {
          goal: 'x'.repeat(5001),
          min_messages: 8,
          max_messages: 4,
        },
        expect: {},
        metrics: [],
      })
    ).toEqual([
      'simulation.goal: at most 5000 characters',
      'simulation.min_messages cannot be above simulation.max_messages',
    ]);
  });

  it('refuses two metrics with one name', () => {
    const metric = { id: 'a', name: 'Polite', class_name: 'NumericJudge' };
    expect(
      specProblems({
        messages: [user('Hi')],
        expect: {},
        metrics: [metric, { ...metric, id: 'b', name: 'polite ' }],
      })
    ).toEqual(['metrics: two metrics share a name']);
  });
});

describe('helpers', () => {
  it('tells whether a test has a simulation', () => {
    expect(hasSimulation(SHAPES.simulation_only)).toBe(true);
    expect(hasSimulation(SHAPES.script)).toBe(false);
  });

  it('finds history and counts the user messages sent', () => {
    expect(historyPlaces(SHAPES.given_history)).toEqual([0, 1]);
    expect(sentMessageCount(SHAPES.given_history)).toBe(1);
    expect(sentMessageCount(SHAPES.script)).toBe(3);
  });

  it('pins a metric to a reply as the fixture does', () => {
    const fixture = SHAPES.metric_on_reply.metrics[0];
    expect(fixture.target).toEqual(replyTarget(1));
    expect(pinnedPlace(fixture)).toBe(1);
    expect(pinnedPlace({ target: { on: 'conversation' } })).toBeNull();
  });

  it('cleans what it saves', () => {
    expect(
      cleanSpec({
        messages: [user(' Hi '), assistant(' Hello '), user('Bye')],
        simulation: null,
        expect: {
          replies: [{ response: 'x' }, { response: '  ', tool_calls: [] }, {}],
        },
        metrics: [],
      })
    ).toEqual({
      messages: [
        { role: 'user', content: 'Hi', files: [] },
        { role: 'assistant', content: 'Hello' },
        { role: 'user', content: 'Bye', files: [] },
      ],
      simulation: null,
      expect: { replies: [{}, { tool_calls: [] }] },
      metrics: [],
    });
  });
});
