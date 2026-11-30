import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';
import { automatedVerdictFor } from '../trace-verdict';

function spanWith(metrics: Record<string, unknown>): SpanNode {
  return {
    trace_metrics: { turn_metrics: { metrics } },
  } as unknown as SpanNode;
}

describe('automatedVerdictFor', () => {
  it('leaves out a metric whose target matched nothing in the trace', () => {
    const verdict = automatedVerdictFor(
      spanWith({
        relevance: { is_successful: true },
        refunds: { is_successful: null, not_applicable: true },
      }),
      []
    );

    expect(verdict).toEqual({
      status: 'Pass',
      passed: true,
      label: 'Passed',
      count: '1/1',
      failed: 0,
    });
  });

  it('counts an inconclusive metric as neither passed nor failed', () => {
    const verdict = automatedVerdictFor(
      spanWith({
        relevance: { is_successful: true },
        tone: { is_successful: null },
      }),
      []
    );

    expect(verdict).toEqual({
      status: 'Inconclusive',
      passed: false,
      label: 'Inconclusive',
      count: '1/1',
      failed: 0,
    });
  });

  it('still fails when a metric failed beside an inconclusive one', () => {
    const verdict = automatedVerdictFor(
      spanWith({
        relevance: { is_successful: false },
        tone: { is_successful: null },
      }),
      []
    );

    expect(verdict?.status).toBe('Fail');
    expect(verdict?.failed).toBe(1);
    expect(verdict?.count).toBe('0/1');
  });

  it('reads a metric a reviewer flipped at its automated value', () => {
    const verdict = automatedVerdictFor(
      spanWith({
        relevance: { is_successful: true, override: { original_value: false } },
      }),
      []
    );

    expect(verdict?.status).toBe('Fail');
  });

  it('judges a child span by the units judged on it', () => {
    const unit = (
      unit_span_id: string,
      verdict: string,
      ok: boolean | null
    ) => ({
      level: 'unit',
      unit_span_id,
      verdict,
      is_successful: ok,
      not_applicable: verdict === 'not_applicable',
    });
    const child = {
      span_id: 'tool',
      metric_results: [
        unit('tool', 'fail', false),
        unit('tool', 'not_applicable', null),
        // A row about another span, or a metric's own row, isn't this span's.
        unit('other', 'pass', true),
        { ...unit('tool', 'pass', true), level: 'metric' },
      ],
    } as unknown as SpanNode;

    expect(automatedVerdictFor(child, [])).toEqual({
      status: 'Fail',
      passed: false,
      label: 'Failed',
      count: '0/1',
      failed: 1,
    });
  });

  it('has no count when nothing reached a verdict', () => {
    const verdict = automatedVerdictFor(
      spanWith({ tone: { is_successful: null } }),
      []
    );
    expect(verdict?.status).toBe('Inconclusive');
    expect(verdict?.count).toBeUndefined();
  });

  it('has no verdict when no metric applied', () => {
    const verdict = automatedVerdictFor(
      spanWith({ refunds: { is_successful: null, not_applicable: true } }),
      []
    );

    expect(verdict).toBeNull();
  });

  describe('conversation results', () => {
    const holding = (span_id: string, start_time: string) =>
      ({
        span_id,
        start_time,
        trace_metrics: {
          conversation_metrics: {
            metrics: { goal: { is_successful: false } },
          },
        },
      }) as unknown as SpanNode;
    const first = holding('first', '2026-11-01T10:00:00Z');
    // A copy an older release left on a later turn.
    const later = holding('later', '2026-11-01T10:01:00Z');

    it('count on the first root', () => {
      expect(automatedVerdictFor(first, [later, first])?.failed).toBe(1);
    });

    it('leave a copy on a later root uncounted', () => {
      expect(automatedVerdictFor(later, [later, first])).toBeNull();
    });
  });
});
