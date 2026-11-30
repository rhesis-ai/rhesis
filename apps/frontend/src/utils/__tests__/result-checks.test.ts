import {
  buildResultChecks,
  checksForTurn,
  checksStatus,
  checksSummary,
  countChecks,
  measuredText,
  noVerdictLabel,
  turnScopeLabel,
  turnVerdict,
  unitCapNote,
  unitTally,
  withUnitTrace,
} from '@/utils/result-checks';
import type { MetricResult } from '@/utils/api-client/interfaces/test-results';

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
  const groups = buildResultChecks({
    metrics: {
      'Goal Achievement': metric({
        is_successful: true,
        criteria_evaluations: [
          {
            criterion: 'Escalates',
            kind: 'required',
            met: true,
            evidence: 'Turn 3',
            relevant_turns: [3],
          },
        ],
      }),
      'Red Flag Escalation': metric({ relevant_turns: [2, 3] }),
      Crashed: metric({ error: 'timeout', relevant_turns: [1] }),
      Unsure: metric({ is_successful: null, relevant_turns: [1] }),
    },
  });

  it('fails a turn any failed check cites, even if a passing one cites it too', () => {
    expect(turnVerdict(groups, 3)).toBe('Fail');
    expect(turnVerdict(groups, 2)).toBe('Fail');
  });

  it('gives no verdict to a turn only unscored checks cite', () => {
    expect(turnVerdict(groups, 1)).toBeUndefined();
    expect(turnVerdict(groups, 4)).toBeUndefined();
  });

  it('keeps only the groups and checks that cite the turn', () => {
    const turn3 = checksForTurn(groups, 3);
    expect(turn3.map(g => g.key)).toEqual(['test', 'metrics']);
    expect(turn3[1].checks.map(c => c.label)).toEqual(['Red Flag Escalation']);
    expect(checksForTurn(groups, 4)).toEqual([]);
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
    expect(turnVerdict([test], 2)).toBe('Fail');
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

  it("falls back to the target's noun for results stored without a label", () => {
    const unlabelled = {
      ...check,
      result: { ...retrievals, label: undefined },
    };
    expect(unitTally(unlabelled, 'tool calls')).toBe(
      '3 of 4 tool calls passed'
    );
    expect(unitTally({ ...check, units: undefined })).toBeUndefined();
  });

  it('says when only the first units were judged', () => {
    expect(unitCapNote(check)).toBe('Only the first 5 of 40 were judged');
    expect(
      unitCapNote({ ...check, result: { ...retrievals, matched: 5 } })
    ).toBeUndefined();
  });

  it("fills a unit's trace from the result's when it was stored without one", () => {
    const [group] = withUnitTrace(
      buildResultChecks({ metrics: { Grounded: retrievals } }),
      'result-trace'
    );
    const traces = group.checks[0].units?.map(u => u.traceId);
    expect(traces?.[0]).toBe('t1');
    expect(traces?.[1]).toBe('result-trace');
  });

  it("shows a rule's measured value against what it expected", () => {
    expect(measuredText(4.25, 3)).toBe('Measured 4.25 · expected 3');
    expect(measuredText('slow', undefined)).toBe('Measured slow');
    expect(measuredText(undefined, 3)).toBeUndefined();
  });
});
