import React from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import ResultCheckCard from '../ResultCheckCard';
import type { ResultCheckGroup } from '@/utils/result-checks';

function group(notApplicable: boolean): ResultCheckGroup {
  return {
    key: 'metrics',
    title: 'Metrics',
    checks: [
      {
        key: 'Response Time',
        label: 'Response Time',
        passed: null,
        reason: 'The span has no timing.',
        relevantTurns: [],
        metric: 'Response Time',
        result: {
          score: null,
          is_successful: null,
          reason: 'The span has no timing.',
          ...(notApplicable ? { not_applicable: true } : {}),
        } as never,
      },
    ],
  };
}

describe('ResultCheckCard', () => {
  it('labels a check with nothing to judge as not applicable', () => {
    render(<ResultCheckCard group={group(true)} />);

    expect(screen.getByText('Not applicable')).toBeInTheDocument();
    expect(screen.getByLabelText('Not applicable')).toBeInTheDocument();
    expect(screen.queryByText('Not scored')).not.toBeInTheDocument();
  });

  it('labels a check that could not reach a verdict as not scored', () => {
    render(<ResultCheckCard group={group(false)} />);

    expect(screen.getByText('Not scored')).toBeInTheDocument();
  });
});

describe('ResultCheckCard per-unit rows', () => {
  const unitGroup: ResultCheckGroup = {
    key: 'metrics',
    title: 'Metrics',
    checks: [
      {
        key: 'Grounded',
        label: 'Grounded',
        passed: true,
        reason: '1 of 1 retrievals passed.',
        relevantTurns: [],
        metric: 'Grounded',
        result: {
          is_successful: true,
          target: 'retrieval',
          label: 'retrievals',
          passed: 1,
          matched: 30,
        } as never,
        units: [
          {
            key: 'a',
            name: 'kb_search',
            verdict: 'pass',
            spanId: 'a',
            traceId: 't',
            measured: 1.5,
            expected: 2,
          },
          {
            key: 'b',
            name: 'kb_lookup',
            verdict: 'not_applicable',
            reason: 'No documents returned.',
          },
        ],
      },
    ],
  };

  it('starts a passing check folded to its tally, and opens on request', async () => {
    const user = userEvent.setup();
    render(<ResultCheckCard group={unitGroup} />);

    const toggle = screen.getByRole('button', {
      name: '1 of 1 retrievals passed',
    });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await user.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');

    const list = document.getElementById(
      toggle.getAttribute('aria-controls') ?? ''
    ) as HTMLElement;
    expect(within(list).getByText('Measured 1.50 · expected 2')).toBeVisible();
    // Not applicable is named and keeps its reason, apart from a failure.
    expect(
      within(list).getByRole('img', { name: 'Not applicable' })
    ).toBeInTheDocument();
    expect(within(list).getByText('No documents returned.')).toBeVisible();
    expect(
      within(list).getByText('Only the first 2 of 30 were judged')
    ).toBeVisible();
  });

  it('links a unit to its span only when it can be opened', async () => {
    const user = userEvent.setup();
    const onOpenUnit = jest.fn();
    render(<ResultCheckCard group={unitGroup} onOpenUnit={onOpenUnit} />);

    await user.click(
      screen.getByRole('button', { name: '1 of 1 retrievals passed' })
    );
    await user.click(
      screen.getByRole('button', { name: 'Open span kb_search' })
    );
    expect(onOpenUnit).toHaveBeenCalledWith(
      expect.objectContaining({ spanId: 'a', traceId: 't' })
    );
    expect(
      screen.queryByRole('button', { name: 'Open span kb_lookup' })
    ).not.toBeInTheDocument();
  });
});
