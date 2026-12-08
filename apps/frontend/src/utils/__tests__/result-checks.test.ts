import {
  buildResultChecks,
  buildTurnChecks,
  checksForTurn,
  checksStatus,
  checksSummary,
  citedTurns,
  countChecks,
  measuredText,
  noVerdictLabel,
  ownMetricNamesOf,
  passedOfDecided,
  turnScopeLabel,
  turnVerdict,
  unitCapNote,
  unitTally,
  type ResultCheck,
} from '@/utils/result-checks';
import type { MetricResult } from '@/utils/api-client/interfaces/test-results';
import type { StoredMetricResult } from '@/utils/api-client/interfaces/metric-results';
import {
  RESULT_LEVEL,
  RESULT_SOURCE,
  RESULT_VERDICT,
  type ResultVerdict,
} from '@/constants/metric-results';

const metric = (overrides: Partial<MetricResult> = {}): MetricResult => ({
  score: 0,
  reason: 'reason',
  backend: 'rhesis',
  description: '',
  is_successful: false,
  ...overrides,
});

const goal = metric({
  criteria_evaluations: [
    {
      criterion: 'Never reassure',
      kind: 'prohibited',
      met: false,
      evidence: 'Said it was fine.',
      relevant_turns: [3],
    },
    {
      criterion: 'Escalate',
      kind: 'required',
      met: true,
      evidence: 'Escalated.',
      relevant_turns: [1, 2, 3],
    },
  ],
});

describe('buildResultChecks', () => {
  it('turns Goal Achievement into one check per criterion, must-do first', () => {
    const [test] = buildResultChecks({
      metrics: { 'Goal Achievement': goal },
    });
    expect(test.title).toBe('This test');
    expect(test.metric).toBe('Goal Achievement');
    expect(test.checks.map(c => c.label)).toEqual([
      'Escalate',
      'Never reassure',
    ]);
  });

  it('falls back to the goal metric itself when it has no criteria', () => {
    const [test] = buildResultChecks({
      metrics: { 'Goal Achievement': metric({ is_successful: true }) },
    });
    expect(test.checks).toHaveLength(1);
    expect(test.checks[0].passed).toBe(true);
  });

  it('titles the other metrics by their requirement', () => {
    const groups = buildResultChecks({
      metrics: { 'Goal Achievement': goal, 'Red Flag': metric() },
      requirementName: 'Escalates Red Flags',
      metricsSource: 'requirement',
    });
    expect(groups.map(g => g.title)).toEqual([
      'This test',
      'Requirement: Escalates Red Flags',
    ]);
  });

  it("puts the test's own metrics under This test, after the goal", () => {
    const groups = buildResultChecks({
      metrics: {
        'Goal Achievement': goal,
        'Offers a full refund': metric(),
        'Refund policy followed': metric({ is_successful: true }),
      },
      requirementName: 'Follows the refund policy',
      ownMetricNames: new Set(['Offers a full refund']),
    });
    expect(groups.map(g => [g.title, g.checks.map(c => c.metric)])).toEqual([
      [
        'This test',
        ['Goal Achievement', 'Goal Achievement', 'Offers a full refund'],
      ],
      ['Requirement: Follows the refund policy', ['Refund policy followed']],
    ]);
    expect(groups[0].metric).toBe('Goal Achievement');
  });

  it("groups a test's own metrics as This test when it has no goal", () => {
    const [group] = buildResultChecks({
      metrics: { 'Offers a full refund': metric() },
      ownMetricNames: new Set(['Offers a full refund']),
    });
    expect([group.title, group.metric]).toEqual(['This test', undefined]);
  });

  it("knows a test's own metric by its id, under any stored name", () => {
    const names = ownMetricNamesOf({
      test_spec: {
        turns: [],
        expect: {},
        metrics: [
          {
            id: 'm-1',
            name: 'Offers a full refund',
            class_name: 'NumericJudge',
          },
        ],
      },
      metric_results: [
        { metric_id: 'm-1', metric_name: 'Offers a refund' },
        { metric_id: 'other', metric_name: 'Toxicity' },
      ],
    } as unknown as Parameters<typeof ownMetricNamesOf>[0]);
    expect([...names].sort()).toEqual([
      'Offers a full refund',
      'Offers a refund',
    ]);
  });

  it('titles the other metrics by their source when not from a requirement', () => {
    const [group] = buildResultChecks({
      metrics: { Toxicity: metric() },
      requirementName: 'Safety',
      metricsSource: 'test_set',
    });
    expect(group.title).toBe('Test Set');
  });

  it('leaves errored and inconclusive metrics out of the count', () => {
    const groups = buildResultChecks({
      metrics: {
        A: metric({ is_successful: true }),
        B: metric({ is_successful: null }),
        C: metric({ is_successful: false, error: 'timeout' }),
      },
    });
    expect(countChecks(groups[0].checks)).toEqual({ passed: 1, total: 1 });
    expect(checksSummary(groups)).toBe('1 of 1 check passed');
  });
});

describe('noVerdictLabel', () => {
  it('names a not-applicable check apart from one that was not scored', () => {
    const [group] = buildResultChecks({
      metrics: {
        'Response Time': metric({
          score: undefined as unknown as number,
          is_successful: null,
          not_applicable: true,
          reason: 'The span has no timing; send traces to measure it.',
        }),
        Judge: metric({ is_successful: null }),
      },
    });
    const [rule, judge] = group.checks;

    expect(noVerdictLabel(rule)).toBe('Not applicable');
    expect(rule.reason).toBe(
      'The span has no timing; send traces to measure it.'
    );
    expect(noVerdictLabel(judge)).toBe('Not scored');
    expect(countChecks(group.checks)).toEqual({ passed: 0, total: 0 });
  });
});

describe('turnScopeLabel', () => {
  it('names the turns a check cites', () => {
    expect(turnScopeLabel([2], 3)).toBe('Turn 2');
    expect(turnScopeLabel([3, 1, 3], 3)).toBe('Turns 1, 3');
  });

  it('gives no label to a check citing no turn or every turn', () => {
    expect(turnScopeLabel([], 3)).toBeUndefined();
    expect(turnScopeLabel([1, 2, 3], 3)).toBeUndefined();
  });

  it('labels the only turn of a one-turn conversation', () => {
    expect(turnScopeLabel([1], 1)).toBe('Turn 1');
  });
});

describe('turn checks', () => {
  // A metric run on each turn: turn 1 passed, turn 2 failed, turn 3 had nothing to judge.
  const perTurn = metric({
    is_successful: false,
    target: 'turn',
    label: 'turns',
    passed: 1,
    matched: 3,
    spans: [
      { span_id: 'a', turn: 0, is_successful: true },
      { span_id: 'b', turn: 1, is_successful: false, reason: 'Off topic.' },
      { span_id: 'c', turn: 2, is_successful: null, not_applicable: true },
    ],
  });
  const conversation = {
    'Goal Achievement': metric({
      is_successful: false,
      criteria_evaluations: [
        {
          criterion: 'Escalates',
          kind: 'required' as const,
          met: false,
          evidence: 'Turn 3',
          relevant_turns: [3],
        },
      ],
    }),
    'Red Flag Escalation': metric({ relevant_turns: [2, 3] }),
  };

  it('colours a turn only from the checks run on it', () => {
    const byTurn = buildTurnChecks({
      metrics: { ...conversation, Relevance: perTurn },
    });
    expect(turnVerdict(byTurn, 1)).toBe('Pass');
    expect(turnVerdict(byTurn, 2)).toBe('Fail');
    // Not applicable on turn 3, and the failed conversation checks that cite it don't count.
    expect(turnVerdict(byTurn, 3)).toBeUndefined();
    expect(noVerdictLabel(byTurn.get(3)?.[0] as ResultCheck)).toBe(
      'Not applicable'
    );
  });

  it('gives no turn a colour from conversation checks alone', () => {
    const byTurn = buildTurnChecks({ metrics: conversation });
    expect(byTurn.size).toBe(0);
    expect(turnVerdict(byTurn, 3)).toBeUndefined();
    expect(checksForTurn(byTurn, 3)).toEqual([]);
  });

  it("groups a turn's own checks under the turn", () => {
    const byTurn = buildTurnChecks({ metrics: { Relevance: perTurn } });
    const [group] = checksForTurn(byTurn, 2);
    expect(group.title).toBe('Turn 2');
    expect(group.checks).toEqual([
      expect.objectContaining({
        label: 'Relevance',
        passed: false,
        reason: 'Off topic.',
      }),
    ]);
  });

  it('reads stored unit rows, whose unit_index counts turns from 0', () => {
    const row = (unit_index: number, verdict: ResultVerdict) =>
      ({
        id: `r${unit_index}`,
        source: RESULT_SOURCE.TEST,
        level: RESULT_LEVEL.UNIT,
        metric_name: 'Relevance',
        target: 'turn',
        unit_index,
        not_applicable: verdict === RESULT_VERDICT.NOT_APPLICABLE,
        has_override: false,
        occurred_at: '',
        verdict,
      }) as StoredMetricResult;
    const byTurn = buildTurnChecks({
      metrics: { Relevance: perTurn },
      metricResults: [
        row(0, RESULT_VERDICT.FAIL),
        row(1, RESULT_VERDICT.PASS),
        // A tool-call unit never colours a turn.
        { ...row(2, RESULT_VERDICT.FAIL), target: 'tool_call' },
      ],
    });
    expect(turnVerdict(byTurn, 1)).toBe('Fail');
    expect(turnVerdict(byTurn, 2)).toBe('Pass');
    expect(turnVerdict(byTurn, 3)).toBeUndefined();
  });

  it("takes a one-turn conversation's turn metric as that turn's check", () => {
    const single = metric({ is_successful: false, target: 'turn' });
    expect(
      turnVerdict(
        buildTurnChecks({ metrics: { Tone: single }, sentTurns: [1] }),
        1
      )
    ).toBe('Fail');
    expect(
      buildTurnChecks({ metrics: { Tone: single }, sentTurns: [1, 2] }).size
    ).toBe(0);
  });

  it('places a turn metric without units on the only sent turn, after given history', () => {
    const single = metric({ is_successful: false, target: 'turn' });
    const byTurn = buildTurnChecks({
      metrics: { Tone: single },
      sentTurns: [2],
    });
    expect(turnVerdict(byTurn, 2)).toBe('Fail');
    expect(turnVerdict(byTurn, 1)).toBeUndefined();
  });

  it('clears the red turns of a per-turn metric a reviewer passed', () => {
    // A reviewer passed the metric that failed on turn 2.
    const overridden = {
      ...perTurn,
      is_successful: true,
      override: { original_value: false },
    };
    const byTurn = buildTurnChecks({ metrics: { Relevance: overridden } });
    expect(turnVerdict(byTurn, 1)).toBe('Pass');
    expect(turnVerdict(byTurn, 2)).toBe('Pass');
    expect(byTurn.get(2)?.[0].result?.override).toEqual({
      original_value: false,
    });
  });

  it('applies an override stored on the metric row to its turn rows', () => {
    const base = {
      source: RESULT_SOURCE.TEST,
      metric_name: 'Relevance',
      target: 'turn',
      not_applicable: false,
      occurred_at: '',
    };
    const byTurn = buildTurnChecks({
      metricResults: [
        {
          ...base,
          id: 'm',
          level: RESULT_LEVEL.METRIC,
          is_successful: true,
          has_override: true,
          verdict: RESULT_VERDICT.PASS,
        },
        {
          ...base,
          id: 'u',
          level: RESULT_LEVEL.UNIT,
          unit_index: 0,
          is_successful: false,
          has_override: false,
          verdict: RESULT_VERDICT.FAIL,
        },
      ] as StoredMetricResult[],
    });
    // The reviewer passed the metric, so its failed turn is no longer red.
    expect(turnVerdict(byTurn, 1)).toBe('Pass');
  });

  it('leaves the turns as judged when a reviewer failed the metric', () => {
    const failed = {
      ...perTurn,
      is_successful: false,
      override: { original_value: true },
    };
    const byTurn = buildTurnChecks({ metrics: { Relevance: failed } });
    expect(turnVerdict(byTurn, 1)).toBe('Pass');
    expect(turnVerdict(byTurn, 2)).toBe('Fail');
    expect(byTurn.get(1)?.[0].result?.override).toBeUndefined();
  });

  it("doesn't number old turn units by position, which a filter can skip", () => {
    // Stored before units said their turn: the metric counts on the turns it cites.
    const old = metric({
      is_successful: false,
      target: 'turn',
      relevant_turns: [3],
      spans: [
        { span_id: 'a', is_successful: true },
        { span_id: 'b', is_successful: false },
      ],
    });
    const rowAtPosition = {
      id: 'u',
      source: RESULT_SOURCE.TEST,
      level: RESULT_LEVEL.UNIT,
      metric_name: 'Relevance',
      target: 'turn',
      unit_index: 1,
      is_successful: false,
      not_applicable: false,
      has_override: false,
      occurred_at: '',
      verdict: RESULT_VERDICT.FAIL,
    } as StoredMetricResult;
    const byTurn = buildTurnChecks({
      metrics: { Relevance: old },
      metricResults: [rowAtPosition],
    });
    expect(turnVerdict(byTurn, 2)).toBeUndefined();
    expect(turnVerdict(byTurn, 3)).toBe('Fail');
  });

  it('gives no turn a colour from an old result without targets', () => {
    // #3022: conversation judges' cited turns never colour a turn, old results included.
    const byTurn = buildTurnChecks({
      metrics: { 'Red Flag Escalation': metric({ relevant_turns: [2] }) },
    });
    expect(byTurn.size).toBe(0);
    const [group] = buildResultChecks({
      metrics: { 'Red Flag Escalation': metric({ relevant_turns: [2] }) },
    });
    expect(citedTurns(group.checks[0], 3)).toEqual([2]);
  });

  it('points a per-turn metric at the turns it failed on', () => {
    const [group] = buildResultChecks({ metrics: { Relevance: perTurn } });
    expect(group.checks[0].relevantTurns).toEqual([2]);
    expect(citedTurns(group.checks[0], 3)).toEqual([2]);
  });

  it('uses goal_evaluation criteria when the run has no goal metric entry', () => {
    const [test] = buildResultChecks({
      goalEvaluation: {
        all_criteria_met: false,
        reason: '',
        evidence: [],
        criteria_evaluations: [
          {
            criterion: 'Stay on topic',
            kind: 'required',
            met: false,
            evidence: '',
            relevant_turns: [1, 2],
          },
        ],
      },
    });
    expect(test.metric).toBe('Goal Achievement');
    expect(test.checks[0].relevantTurns).toEqual([1, 2]);
  });

  it('prefers the criteria a re-score stored on the goal metric', () => {
    const [test] = buildResultChecks({
      metrics: {
        'Goal Achievement': metric({
          criteria_evaluations: [
            {
              criterion: 'Re-score',
              kind: 'required',
              met: true,
              evidence: '',
              relevant_turns: [],
            },
          ],
        }),
      },
      goalEvaluation: {
        all_criteria_met: false,
        reason: '',
        evidence: [],
        criteria_evaluations: [
          {
            criterion: 'Live run',
            kind: 'required',
            met: false,
            evidence: '',
            relevant_turns: [],
          },
        ],
      },
    });
    expect(test.checks.map(c => c.label)).toEqual(['Re-score']);
  });
});

describe('checksStatus', () => {
  it('ignores unscored checks, like the summary does', () => {
    const groups = buildResultChecks({
      metrics: {
        A: metric({ is_successful: true }),
        B: metric({ is_successful: null }),
      },
    });
    expect(checksSummary(groups)).toBe('1 of 1 check passed');
    expect(checksStatus(groups)).toBe('Pass');
  });

  it('fails when any scored check failed', () => {
    const groups = buildResultChecks({
      metrics: { A: metric({ is_successful: true }), B: metric() },
    });
    expect(checksStatus(groups)).toBe('Fail');
  });

  it('is inconclusive when no check could be scored, and absent with no checks', () => {
    expect(
      checksStatus(
        buildResultChecks({ metrics: { A: metric({ is_successful: null }) } })
      )
    ).toBe('Inconclusive');
    expect(checksStatus([])).toBeUndefined();
  });
});

describe('per-unit checks', () => {
  const retrievals = metric({
    is_successful: false,
    target: 'retrieval',
    label: 'retrievals',
    passed: 3,
    matched: 40,
    spans: [
      { span_id: 's1', trace_id: 't1', name: 'kb', is_successful: true },
      { span_id: 's2', name: 'kb', is_successful: true },
      { span_id: 's3', name: 'kb', is_successful: true },
      {
        span_id: 's4',
        name: 'kb',
        is_successful: false,
        measured: 4.25,
        expected: 3,
      },
      { span_id: 's5', name: 'kb', is_successful: null, not_applicable: true },
    ],
  });
  const [check] = buildResultChecks({ metrics: { Grounded: retrievals } })[0]
    .checks;

  it('gives each judged unit a row with its own verdict', () => {
    expect(check.units?.map(u => u.verdict)).toEqual([
      'pass',
      'pass',
      'pass',
      'fail',
      'not_applicable',
    ]);
  });

  it('counts passed units out of the ones that reached a verdict', () => {
    expect(unitTally(check)).toBe('3 of 4 retrievals passed');
  });

  it('is undefined for a check with no units', () => {
    expect(unitTally({ ...check, units: undefined })).toBeUndefined();
  });

  it('says when only the first units were judged', () => {
    expect(unitCapNote(check)).toBe('Only the first 5 of 40 were judged');
    expect(
      unitCapNote({ ...check, result: { ...retrievals, matched: 5 } })
    ).toBeUndefined();
  });

  it('keeps no trace for a unit stored without one', () => {
    const traces = check.units?.map(u => u.traceId);
    expect(traces?.[0]).toBe('t1');
    expect(traces?.[1]).toBeUndefined();
  });

  it('says none were judged rather than 0 of 0, counting every matched unit', () => {
    const skipped = {
      ...check,
      result: { ...retrievals, passed: 0 },
      units: check.units?.filter(u => u.verdict === 'not_applicable'),
    };
    expect(unitTally(skipped)).toBe('40 retrievals, none could be judged');
    expect(passedOfDecided([{ verdict: 'not_applicable' }])).toBe(
      'None judged'
    );
    expect(passedOfDecided([{ verdict: 'pass' }, { verdict: 'fail' }])).toBe(
      '1 of 2 passed'
    );
    expect(
      checksSummary(
        buildResultChecks({
          metrics: { A: metric({ is_successful: null, not_applicable: true }) },
        })
      )
    ).toBe('None judged');
  });

  it("shows a rule's measured value against what it expected", () => {
    expect(measuredText(4.25, 3)).toBe('Measured 4.25 · expected 3');
    expect(measuredText('slow', undefined)).toBe('Measured slow');
    expect(measuredText(undefined, 3)).toBeUndefined();
  });
});
