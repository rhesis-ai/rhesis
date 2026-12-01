import React from 'react';
import { render, screen } from '@testing-library/react';
import { axe } from 'jest-axe';
import ResultVerdictIcon, {
  NeutralVerdictText,
  knownVerdict,
} from '../ResultVerdictIcon';

describe('ResultVerdictIcon', () => {
  it('names each verdict, with its context', () => {
    render(<ResultVerdictIcon verdict="fail" context="Evaluation" />);
    expect(
      screen.getByRole('img', { name: 'Evaluation: Failed' })
    ).toBeInTheDocument();
  });

  it('reads a verdict this client does not know as inconclusive', () => {
    render(<ResultVerdictIcon verdict="skipped" />);
    const icon = screen.getByRole('img', { name: 'Inconclusive' });
    expect(icon).toHaveAttribute('data-verdict', 'inconclusive');
    expect(knownVerdict(undefined)).toBe('inconclusive');
    expect(knownVerdict('pass')).toBe('pass');
  });

  it('spells out the two neutral verdicts, and nothing for a pass or a fail', () => {
    const { rerender, container } = render(
      <NeutralVerdictText verdict="not_applicable" />
    );
    expect(
      screen.getByText('Not applicable: nothing to judge')
    ).toBeInTheDocument();
    rerender(<NeutralVerdictText verdict="inconclusive" />);
    expect(
      screen.getByText('Inconclusive: no verdict reached')
    ).toBeInTheDocument();
    rerender(<NeutralVerdictText verdict="pass" />);
    expect(container).toBeEmptyDOMElement();
  });

  it('has no axe violations for any verdict', async () => {
    const { container } = render(
      <div>
        {['pass', 'fail', 'inconclusive', 'not_applicable'].map(v => (
          <ResultVerdictIcon key={v} verdict={v} />
        ))}
      </div>
    );
    expect(await axe(container)).toHaveNoViolations();
  });
});
