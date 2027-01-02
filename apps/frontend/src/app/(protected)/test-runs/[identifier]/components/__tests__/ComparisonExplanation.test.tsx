import React from 'react';
import { render, screen } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import ComparisonExplanation from '../ComparisonExplanation';

const counted = {
  what: '`get_order` returned nothing',
  failing: '21 of 21',
  passing: '0 of 21',
  example: 'result-1',
};
const noticed = {
  what: 'The tool call leaves out the prefix',
  failing: '20 of 21',
  passing: '1 of 21',
};
const BUTTON = { name: 'Explain with a model' };

const needed = { onShowExample: jest.fn() };

describe('ComparisonExplanation', () => {
  it('shows what was counted and what a model noticed', async () => {
    const { container } = render(
      <ComparisonExplanation
        {...needed}
        explanation={{
          differences: [counted],
          model: { summary: 'The prefix is cut off.', differences: [noticed] },
        }}
        onExplain={jest.fn()}
      />
    );
    expect(screen.getAllByRole('row').map(row => row.textContent)).toEqual([
      'What happenedIn failing trialsIn passing trialsExample',
      'get_order returned nothing21 of 210 of 21Show an example',
      'The tool call leaves out the prefixSuggested by a model, confirmed by counting20 of 211 of 21',
    ]);
    expect(screen.queryByRole('button', BUTTON)).not.toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('offers a model when none has looked yet', async () => {
    const onExplain = jest.fn();
    render(
      <ComparisonExplanation
        {...needed}
        explanation={{ differences: [counted] }}
        onExplain={onExplain}
      />
    );
    await userEvent.click(screen.getByRole('button', BUTTON));
    expect(onExplain).toHaveBeenCalledTimes(1);
  });

  it('offers no model to someone who may not store a comparison', () => {
    render(
      <ComparisonExplanation
        {...needed}
        explanation={{ differences: [counted] }}
      />
    );
    expect(screen.queryByRole('button', BUTTON)).not.toBeInTheDocument();
  });

  it('opens the example of a line', async () => {
    const onShowExample = jest.fn();
    render(
      <ComparisonExplanation
        {...needed}
        onShowExample={onShowExample}
        explanation={{ differences: [counted] }}
      />
    );
    await userEvent.click(
      screen.getByRole('button', {
        name: 'Show an example: get_order returned nothing',
      })
    );
    expect(onShowExample).toHaveBeenCalledWith('result-1');
  });

  it('says when a model found nothing, and why none could look', () => {
    const { rerender } = render(
      <ComparisonExplanation
        {...needed}
        explanation={{ differences: [], model: {} }}
      />
    );
    expect(screen.getByText('Nothing stands out.')).toBeInTheDocument();
    rerender(
      <ComparisonExplanation
        {...needed}
        explanation={{ differences: [], note: 'No model could look.' }}
      />
    );
    expect(screen.getByText('No model could look.')).toBeInTheDocument();
  });
});
