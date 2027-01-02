import React from 'react';
import { render, screen } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import ComparisonVerdict, { noiseSentence } from '../ComparisonVerdict';
import type {
  ComparedMetric,
  RunComparison,
} from '@/utils/api-client/interfaces/test-run';

const metric = (overrides: Partial<ComparedMetric> = {}): ComparedMetric => ({
  name: 'Factual Accuracy',
  tests: 8,
  before: 0.208,
  after: 0.917,
  delta: 0.708,
  noise: 0.542,
  p: 0.0312,
  verdict: 'better',
  ...overrides,
});

const comparison = (overrides: Partial<RunComparison> = {}): RunComparison => ({
  verdict: 'better',
  metrics: [metric()],
  ...overrides,
});

describe('ComparisonVerdict', () => {
  it('says better with the metric before and after', () => {
    render(<ComparisonVerdict comparison={comparison()} />);
    expect(screen.getByText('Better')).toBeInTheDocument();
    expect(screen.getByText('Factual Accuracy: 21% → 92%')).toBeInTheDocument();
  });

  it('says that the rates count trials when tests played several times', () => {
    render(
      <ComparisonVerdict
        comparison={comparison({
          run: { trials: 3 },
          baseline: { trials: 1 },
          held_out: metric(),
        })}
      />
    );
    expect(
      screen.getByText('Factual Accuracy: 21% → 92% of trials')
    ).toBeInTheDocument();
    expect(
      screen.getByText('Held-out tests (8): 21% → 92% of trials, Better')
    ).toBeInTheDocument();
  });

  it('adds what a model summed up', () => {
    const explanation = {
      differences: [],
      model: { summary: 'The prefix is cut off.' },
    };
    render(<ComparisonVerdict comparison={comparison({ explanation })} />);
    expect(screen.getByText('The prefix is cut off.')).toBeInTheDocument();
  });

  it('puts the noise band in a sentence', () => {
    expect(noiseSentence(metric())).toBe(
      'Outside the noise band of ±54 points (p 0.0312).'
    );
    expect(
      noiseSentence(metric({ verdict: 'not_distinguishable', p: 0.4 }))
    ).toBe('Within the noise band of ±54 points (p 0.4).');
  });

  it('says worse', () => {
    render(
      <ComparisonVerdict
        comparison={comparison({
          verdict: 'worse',
          metrics: [metric({ before: 0.9, after: 0.4, verdict: 'worse' })],
        })}
      />
    );
    expect(screen.getByText('Worse')).toBeInTheDocument();
    expect(screen.getByText('Factual Accuracy: 90% → 40%')).toBeInTheDocument();
  });

  it('shows the number behind the verdict, not the first one listed', () => {
    render(
      <ComparisonVerdict
        comparison={comparison({
          verdict: 'worse',
          metrics: [
            metric({
              name: 'Passed every check',
              verdict: 'not_distinguishable',
            }),
            metric({
              name: 'Tone',
              before: 0.9,
              after: 0.4,
              verdict: 'worse',
            }),
          ],
        })}
      />
    );
    expect(screen.getByText('Tone: 90% → 40%')).toBeInTheDocument();
    expect(screen.queryByText(/Passed every check/)).not.toBeInTheDocument();
  });

  it('says no clear change, with what would settle it', () => {
    const settle =
      'Run the new code again with trials=6 to settle Factual Accuracy.';
    render(
      <ComparisonVerdict
        comparison={comparison({
          verdict: 'not_distinguishable',
          metrics: [metric({ verdict: 'not_distinguishable', p: 0.4 })],
          runs_needed: settle,
        })}
      />
    );
    expect(screen.getByText('No clear change')).toBeInTheDocument();
    expect(screen.getByText(settle)).toBeInTheDocument();
  });

  it('says too few tests, with the note', () => {
    const note =
      'Only 5 tests changed on Factual Accuracy; add tests until at least 6 change.';
    render(
      <ComparisonVerdict
        comparison={comparison({
          verdict: 'too_few_tests',
          metrics: [metric({ verdict: 'too_few_tests' })],
          runs_needed: note,
        })}
      />
    );
    expect(screen.getByText('Too few tests to tell')).toBeInTheDocument();
    expect(screen.getByText(note)).toBeInTheDocument();
  });

  it('gives the held-out tests a verdict of their own', () => {
    render(
      <ComparisonVerdict
        comparison={comparison({
          held_out: metric({
            tests: 7,
            before: 0.9,
            after: 0.4,
            verdict: 'worse',
          }),
        })}
      />
    );
    expect(
      screen.getByText('Held-out tests (7): 90% → 40%, Worse')
    ).toBeInTheDocument();
  });

  it('says when there is no verdict', () => {
    render(<ComparisonVerdict comparison={null} />);
    expect(
      screen.getByText(/No verdict for these two runs/)
    ).toBeInTheDocument();
  });

  it('has no axe violations', async () => {
    const { container } = render(
      <ComparisonVerdict comparison={comparison()} />
    );
    expect(await axe(container)).toHaveNoViolations();
  });
});
