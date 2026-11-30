import React from 'react';
import { render, screen } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';

import TargetEstimatePanel from '../TargetEstimatePanel';
import type { MetricTargetEstimate } from '@/utils/api-client/interfaces/metric';

const PRICED: MetricTargetEstimate = {
  judged_units_per_trace: 2.6,
  model_calls_per_unit: 1,
  model_calls_per_trace: 2.6,
  input_tokens_per_call: 1830,
  output_tokens_per_call: 300,
  model: 'openai/gpt-4o-mini',
  cost_usd_per_trace: 0.0021,
  cost_usd_per_1000_traces: 2.1,
  capped_traces: 0,
};

function renderPanel(
  estimate: MetricTargetEstimate | undefined,
  overrides: Partial<React.ComponentProps<typeof TargetEstimatePanel>> = {}
) {
  return render(
    <TargetEstimatePanel
      estimate={estimate}
      stale={false}
      traces={50}
      blocked={null}
      {...overrides}
    />
  );
}

function panel() {
  return screen.getByRole('region', { name: 'Estimated cost' });
}

describe('TargetEstimatePanel', () => {
  it('shows calls per trace and the cost per 1,000 traces, as an estimate', async () => {
    const { container } = renderPanel(PRICED);

    expect(panel()).toHaveTextContent('2.6model calls per trace');
    expect(panel()).toHaveTextContent('$2.10per 1,000 traces');
    expect(panel()).toHaveTextContent(
      'An estimate from the same 50 traces. Real prompts vary'
    );
    expect(panel()).toHaveTextContent(
      'About 1,830 input tokens and 300 output tokens per call.'
    );
    expect(panel()).toHaveTextContent(
      'Priced as openai/gpt-4o-mini, $0.0021 per trace.'
    );
    expect(await axe(container)).toHaveNoViolations();
  });

  it('shows calls and tokens when the model has no price', async () => {
    const { container } = renderPanel({
      ...PRICED,
      model: 'rhesis/rhesis',
      cost_usd_per_trace: null,
      cost_usd_per_1000_traces: null,
    });

    expect(panel()).toHaveTextContent('No priceper 1,000 traces');
    expect(panel()).toHaveTextContent(
      'rhesis/rhesis has no listed price, so only calls and tokens are shown.'
    );
    expect(await axe(container)).toHaveNoViolations();
  });

  it('says when only the first units of some traces are judged', () => {
    renderPanel({ ...PRICED, capped_traces: 2 });

    expect(panel()).toHaveTextContent(
      '2 traces have more units than a metric judges, so only the first ones count.'
    );
  });

  it("says a framework or code metric can't be estimated", async () => {
    const { container } = renderPanel({
      ...PRICED,
      model_calls_per_unit: null,
      model_calls_per_trace: null,
      input_tokens_per_call: null,
      output_tokens_per_call: null,
      model: null,
      cost_usd_per_trace: null,
      cost_usd_per_1000_traces: null,
    });

    expect(panel()).toHaveTextContent("can't be counted ahead of time");
    expect(panel()).toHaveTextContent('2.6 units would be judged per trace.');
    expect(await axe(container)).toHaveNoViolations();
  });

  it('says a rule costs nothing', async () => {
    const { container } = renderPanel({
      ...PRICED,
      model_calls_per_unit: 0,
      model_calls_per_trace: 0,
      model: null,
      input_tokens_per_call: null,
      output_tokens_per_call: null,
      cost_usd_per_trace: 0,
      cost_usd_per_1000_traces: 0,
    });

    expect(panel()).toHaveTextContent(
      'A rule makes no model calls, so judging costs nothing.'
    );
    expect(await axe(container)).toHaveNoViolations();
  });

  it('waits for traces', async () => {
    const { container } = renderPanel(
      { ...PRICED, judged_units_per_trace: 0, model_calls_per_trace: 0 },
      { traces: 0 }
    );

    expect(panel()).toHaveTextContent(
      'The estimate appears once the project has traces.'
    );
    expect(await axe(container)).toHaveNoViolations();
  });

  it('is busy while loading and says why when blocked', async () => {
    const { container, rerender } = renderPanel(undefined, { stale: true });
    expect(panel()).toHaveAttribute('aria-busy', 'true');
    expect(await axe(container)).toHaveNoViolations();

    rerender(
      <TargetEstimatePanel
        estimate={undefined}
        stale={false}
        traces={undefined}
        blocked="The preview runs once the target is complete."
      />
    );
    expect(panel()).toHaveTextContent(
      'The preview runs once the target is complete.'
    );
    expect(await axe(container)).toHaveNoViolations();
  });
});
