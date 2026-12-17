import React from 'react';
import { render, screen } from '@/test-utils';
import '@testing-library/jest-dom';
import RunUsageLines from '../RunUsageLines';
import type { TraceMetricsResponse } from '@/utils/api-client/interfaces/telemetry';

function usage(
  overrides: Partial<TraceMetricsResponse> = {}
): TraceMetricsResponse {
  return {
    total_traces: 60,
    enriched_traces: 60,
    priced_traces: 60,
    total_spans: 180,
    total_tokens: 112557,
    total_input_tokens: 90000,
    total_output_tokens: 22557,
    total_cost_usd: 0.03,
    total_input_cost_usd: 0.02,
    total_output_cost_usd: 0.01,
    models_used: ['gemini-2.5-flash'],
    providers_used: ['gemini'],
    error_spans: 0,
    error_rate: 0,
    avg_duration_ms: 1,
    p50_duration_ms: 1,
    p95_duration_ms: 1,
    p99_duration_ms: 1,
    operation_breakdown: {},
    ...overrides,
  };
}

describe('RunUsageLines', () => {
  it('shows what the run spent, on how many tokens, with which model', () => {
    render(<RunUsageLines usage={usage()} />);

    expect(screen.getByText('$0.03')).toBeInTheDocument();
    expect(screen.getByText('112,557')).toBeInTheDocument();
    expect(screen.getByText('gemini/gemini-2.5-flash')).toBeInTheDocument();
  });

  it('renders nothing before the numbers arrive', () => {
    const { container } = render(<RunUsageLines usage={null} />);

    expect(container).toBeEmptyDOMElement();
  });

  it('renders nothing for a run that traced nothing', () => {
    // Half a comparison invites the reader to infer the other half.
    const { container } = render(
      <RunUsageLines usage={usage({ total_traces: 0 })} />
    );

    expect(container).toBeEmptyDOMElement();
  });

  it('says there is no cost data rather than showing a zero nobody computed', () => {
    render(
      <RunUsageLines usage={usage({ priced_traces: 0, total_cost_usd: 0 })} />
    );

    expect(screen.getByText('No cost data')).toBeInTheDocument();
    expect(screen.queryByText('$0.00')).not.toBeInTheDocument();
  });

  it('shows $0.00 for a run that was priced and free', () => {
    render(<RunUsageLines usage={usage({ total_cost_usd: 0 })} />);

    expect(screen.getByText('$0.00')).toBeInTheDocument();
  });

  it('omits the model line when the run reported none', () => {
    render(
      <RunUsageLines usage={usage({ models_used: [], providers_used: [] })} />
    );

    expect(screen.queryByText('Model:')).not.toBeInTheDocument();
    expect(screen.getByText('112,557')).toBeInTheDocument();
  });

  describe('the token delta', () => {
    it('marks a run that used fewer tokens as the improvement', () => {
      render(
        <RunUsageLines
          usage={usage({ total_tokens: 100000 })}
          compareTo={usage({ total_tokens: 112557 })}
        />
      );

      const delta = screen.getByText('(\u221212,557)');
      expect(delta).toBeInTheDocument();
      expect(delta).toHaveStyle({ color: '#38ad87' });
    });

    it('marks a run that used more tokens as the regression', () => {
      render(
        <RunUsageLines
          usage={usage({ total_tokens: 130000 })}
          compareTo={usage({ total_tokens: 112557 })}
        />
      );

      expect(screen.getByText('(+17,443)')).toBeInTheDocument();
    });

    it('says nothing when both runs used the same tokens', () => {
      render(<RunUsageLines usage={usage()} compareTo={usage()} />);

      expect(screen.queryByText(/\(/)).not.toBeInTheDocument();
    });

    it('compares tokens even where cost could not be compared', () => {
      // Tokens come off the spans, so they are known whether or not anything
      // was priced. An unpriced baseline should not cost the reader both.
      render(
        <RunUsageLines
          usage={usage({ total_tokens: 130000 })}
          compareTo={usage({
            total_tokens: 112557,
            priced_traces: 0,
            total_cost_usd: 0,
          })}
        />
      );

      expect(screen.getByText('(+17,443)')).toBeInTheDocument();
      expect(screen.queryByText(/\$/)).toBeInTheDocument();
    });

    it('says nothing against a baseline that traced nothing', () => {
      render(
        <RunUsageLines
          usage={usage()}
          compareTo={usage({ total_traces: 0, total_tokens: 0 })}
        />
      );

      expect(screen.queryByText(/\(/)).not.toBeInTheDocument();
    });
  });

  describe('the cost delta', () => {
    it('reads as an improvement when the run got cheaper', () => {
      render(
        <RunUsageLines
          usage={usage({ total_cost_usd: 0.03 })}
          compareTo={usage({ total_cost_usd: 0.05 })}
        />
      );

      // Cheaper is better, so it is coloured the opposite way from pass rate.
      const delta = screen.getByText('(−$0.02)');
      expect(delta).toBeInTheDocument();
      expect(delta).toHaveStyle({ color: '#38ad87' });
    });

    it('reads as a regression when the run got more expensive', () => {
      render(
        <RunUsageLines
          usage={usage({ total_cost_usd: 0.09 })}
          compareTo={usage({ total_cost_usd: 0.05 })}
        />
      );

      expect(screen.getByText('(+$0.04)')).toBeInTheDocument();
    });

    it('writes both runs and the change to the same decimals', () => {
      const current = usage({ total_cost_usd: 0.010535 });
      const baseline = usage({ total_cost_usd: 0.009834 });
      const { unmount } = render(
        <RunUsageLines usage={current} compareTo={baseline} />
      );

      // Sized alone, the current run read "$0.01" beside a baseline of "$0.0098".
      expect(screen.getByText('$0.010535')).toBeInTheDocument();
      expect(screen.getByText('(+$0.000701)')).toBeInTheDocument();
      unmount();

      render(<RunUsageLines usage={baseline} pairedWith={current} />);
      expect(screen.getByText('$0.009834')).toBeInTheDocument();
    });

    it('says nothing when the two runs cost the same', () => {
      render(
        <RunUsageLines
          usage={usage({ total_cost_usd: 0.05 })}
          compareTo={usage({ total_cost_usd: 0.05 })}
        />
      );

      expect(screen.queryByText(/\(/)).not.toBeInTheDocument();
    });

    it('says nothing when the difference is only floating-point noise', () => {
      // 0.1 * 3 is not 0.3 in binary floating point; the remainder is around
      // 1e-17, which is not zero and which formatCost prints as "$0.000000".
      render(
        <RunUsageLines
          usage={usage({ total_cost_usd: 0.1 * 3 })}
          compareTo={usage({ total_cost_usd: 0.3 })}
        />
      );

      expect(screen.getByText('$0.30')).toBeInTheDocument();
      expect(screen.queryByText(/\(/)).not.toBeInTheDocument();
    });

    it('still shows a difference small enough to need six decimals', () => {
      // The rounding must not swallow a real delta: formatCost prints six
      // places below a tenth of a cent, so the guard rounds no further.
      render(
        <RunUsageLines
          usage={usage({ total_cost_usd: 0.000003 })}
          compareTo={usage({ total_cost_usd: 0.000001 })}
        />
      );

      expect(screen.getByText('(+$0.000002)')).toBeInTheDocument();
    });

    it('never compares against a cost nobody computed', () => {
      // A -100% against an unpriced baseline would be a fabricated saving.
      render(
        <RunUsageLines
          usage={usage({ total_cost_usd: 0.05 })}
          compareTo={usage({ priced_traces: 0, total_cost_usd: 0 })}
        />
      );

      expect(screen.getByText('$0.05')).toBeInTheDocument();
      expect(screen.queryByText(/\(/)).not.toBeInTheDocument();
    });

    it('shows no delta on the baseline side', () => {
      render(<RunUsageLines usage={usage({ total_cost_usd: 0.03 })} />);

      expect(screen.queryByText(/\(/)).not.toBeInTheDocument();
    });
  });
});
