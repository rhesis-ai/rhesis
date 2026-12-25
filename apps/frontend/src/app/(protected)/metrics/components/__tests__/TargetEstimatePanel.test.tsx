import React from 'react';
import { render, screen } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';

import TargetEstimatePanel, {
  estimateAnnouncement,
  formatCount,
  formatUsd,
  plural,
} from '../TargetEstimatePanel';
import type { MetricTargetEstimate } from '@/utils/api-client/interfaces/metric';

const mockAnnounce = jest.fn();
jest.mock('@/components/common/LiveAnnouncer', () => ({
  useAnnounce: () => mockAnnounce,
}));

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
  sampled_units: 5,
  not_applicable_units: 0,
  failed_units: 0,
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
      error={null}
      blocked={null}
      {...overrides}
    />
  );
}

function panel() {
  return screen.getByRole('region', { name: 'Estimated judging cost' });
}

beforeEach(() => mockAnnounce.mockClear());

describe('TargetEstimatePanel', () => {
  it('says what the estimate covers, on a button anyone can reach', async () => {
    const { container } = renderPanel(PRICED);

    const help = screen.getByRole('button', {
      name: 'What this estimate covers',
    });
    await userEvent.setup().hover(help);
    const tip = await screen.findByRole('tooltip');
    expect(tip).toHaveTextContent(/judge would spend on model calls/);
    // The spend it is not: the question the figures alone leave open.
    expect(tip).toHaveTextContent(/Running the tests/);
    expect(await axe(container)).toHaveNoViolations();
  });

  it('shows calls per trace and the cost per 1,000 traces, as an estimate', async () => {
    const { container } = renderPanel(PRICED);

    expect(panel()).toHaveTextContent('2.6model calls per trace');
    expect(panel()).toHaveTextContent('$2.10per 1,000 traces');
    expect(panel()).toHaveTextContent(
      'An estimate from the same 50 traces, as production would judge them.'
    );
    expect(panel()).toHaveTextContent(
      'About 1,830 input tokens and 300 output tokens per call.'
    );
    expect(panel()).toHaveTextContent(
      'Priced as openai/gpt-4o-mini, $0.0021 per trace.'
    );
    expect(mockAnnounce).toHaveBeenCalledWith(
      'Estimated judging cost, 2.6 model calls per trace and $2.10 per 1,000 traces.'
    );
    expect(await axe(container)).toHaveNoViolations();
  });

  it('names a missing price only when the model has none', async () => {
    const { container } = renderPanel({
      ...PRICED,
      model: 'rhesis/rhesis',
      cost_usd_per_trace: null,
      cost_usd_per_1000_traces: null,
    });

    expect(panel()).toHaveTextContent('Not pricedper 1,000 traces');
    expect(panel()).toHaveTextContent(
      'rhesis/rhesis has no listed price, so only calls and tokens are shown.'
    );
    expect(await axe(container)).toHaveNoViolations();
  });

  it("says when the prompt couldn't be rendered, not that the price is missing", async () => {
    const { container } = renderPanel({
      ...PRICED,
      input_tokens_per_call: null,
      cost_usd_per_trace: null,
      cost_usd_per_1000_traces: null,
      failed_units: 5,
    });

    expect(panel()).toHaveTextContent(
      "Its prompt couldn't be rendered for these units, so it isn't priced."
    );
    expect(panel()).toHaveTextContent(
      "5 of 5 sampled units couldn't be rendered. They count as calls."
    );
    expect(panel()).not.toHaveTextContent('no listed price');
    expect(await axe(container)).toHaveNoViolations();
  });

  it('costs nothing when the target picks nothing', async () => {
    const { container } = renderPanel({
      ...PRICED,
      judged_units_per_trace: 0,
      model_calls_per_trace: 0,
      input_tokens_per_call: null,
      cost_usd_per_trace: 0,
      cost_usd_per_1000_traces: 0,
      sampled_units: 0,
    });

    expect(panel()).toHaveTextContent('$0.00per 1,000 traces');
    expect(panel()).toHaveTextContent('0 units judged per trace');
    expect(panel()).not.toHaveTextContent('no listed price');
    expect(await axe(container)).toHaveNoViolations();
  });

  it('says how many sampled units needed no model call', async () => {
    const { container } = renderPanel({
      ...PRICED,
      model_calls_per_trace: 1.3,
      not_applicable_units: 2,
      sampled_units: 4,
    });

    expect(panel()).toHaveTextContent(
      '2 of 4 sampled units needed no model call, so they count none.'
    );
    expect(await axe(container)).toHaveNoViolations();
  });

  it('says when only the first units of a turn are judged', async () => {
    const { container } = renderPanel({ ...PRICED, capped_traces: 2 });

    expect(panel()).toHaveTextContent(
      '2 traces have a turn with more units than a metric judges, so only its first ones count.'
    );
    expect(await axe(container)).toHaveNoViolations();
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
    expect(mockAnnounce).not.toHaveBeenCalled();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('says it is working while it loads, and is busy', async () => {
    const { container } = renderPanel(undefined, { stale: true });

    expect(panel()).toHaveAttribute('aria-busy', 'true');
    expect(screen.getByRole('status')).toHaveTextContent(
      'Working out the estimate'
    );
    expect(await axe(container)).toHaveNoViolations();
  });

  it('says why when blocked', async () => {
    const { container } = renderPanel(undefined, {
      traces: undefined,
      blocked: 'The preview runs once the target is complete.',
    });

    expect(panel()).toHaveTextContent(
      'The preview runs once the target is complete.'
    );
    expect(await axe(container)).toHaveNoViolations();
  });

  it("shows the API's refusal of a target the metric can't take", async () => {
    const { container } = renderPanel(undefined, {
      error: new Error(
        "API error: 422 - This metric can't judge 'tool_call'. Choices: Each turn (turn)."
      ),
    });

    expect(screen.getByTestId('target-estimate-error')).toHaveTextContent(
      "This metric can't judge 'tool_call'"
    );
    expect(await axe(container)).toHaveNoViolations();
  });
});

describe('estimate numbers', () => {
  it('keeps small and fractional counts readable', () => {
    expect(formatCount(0.02)).toBe('0.02');
    expect(formatCount(0.96)).toBe('0.96');
    expect(formatCount(2.64)).toBe('2.6');
    expect(formatCount(65)).toBe('65');
    expect(plural(0.96, 'unit', 'units')).toBe('0.96 units');
    expect(plural(1, 'unit', 'units')).toBe('1 unit');
  });

  it('shows cents from a cent up, and significant digits below', () => {
    expect(formatUsd(0.5)).toBe('$0.50');
    expect(formatUsd(0.1)).toBe('$0.10');
    expect(formatUsd(2.1)).toBe('$2.10');
    expect(formatUsd(0)).toBe('$0.00');
    expect(formatUsd(0.002134)).toBe('$0.00213');
  });

  it('announces an estimate it cannot make', () => {
    expect(
      estimateAnnouncement({ ...PRICED, model_calls_per_unit: null })
    ).toBe('Estimated judging cost not known ahead for this metric.');
  });
});
