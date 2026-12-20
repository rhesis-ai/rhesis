import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import TestInputScreen from '../TestInputScreen';
import {
  GENERATION_FACET_DESCRIPTIONS,
  GenerationFacet,
} from '@/constants/generation-facet';

jest.mock('../shared/SourceSelector', () => ({
  __esModule: true,
  default: () => <div data-testid="source-selector" />,
}));

jest.mock('@/components/common/ModelSelector', () => ({
  __esModule: true,
  default: () => <div data-testid="model-selector" />,
}));

function renderScreen(
  props: Partial<React.ComponentProps<typeof TestInputScreen>> = {}
) {
  return render(
    <TestInputScreen
      onContinue={jest.fn()}
      selectedSourceIds={[]}
      onSourcesChange={jest.fn()}
      selectedModelId={null}
      onModelChange={jest.fn()}
      {...props}
    />
  );
}

describe('TestInputScreen facet choice', () => {
  it('offers scripted, simulated and both', () => {
    renderScreen({ onFacetChange: jest.fn() });
    const group = screen.getByRole('group', { name: 'What to generate' });
    expect(group).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Scripted' })).toHaveAttribute(
      'aria-pressed',
      'true'
    );
    expect(
      screen.getByRole('button', { name: 'Simulated' })
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Both' })).toBeInTheDocument();
    expect(
      screen.queryByRole('button', {
        name: /single-turn|multi-turn|questions|conversations/i,
      })
    ).not.toBeInTheDocument();
  });

  it('reports the chosen facet', async () => {
    const onFacetChange = jest.fn();
    renderScreen({ onFacetChange });
    await userEvent.click(screen.getByRole('button', { name: 'Both' }));
    expect(onFacetChange).toHaveBeenCalledWith(GenerationFacet.BOTH);
  });

  it('describes the current choice', () => {
    renderScreen({
      facet: GenerationFacet.SIMULATED,
      onFacetChange: jest.fn(),
    });
    expect(
      screen.getByText(GENERATION_FACET_DESCRIPTIONS[GenerationFacet.SIMULATED])
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Simulated' })).toHaveAttribute(
      'aria-pressed',
      'true'
    );
  });

  it('ignores a click on the already selected option', async () => {
    const onFacetChange = jest.fn();
    renderScreen({ facet: GenerationFacet.SCRIPTED, onFacetChange });
    await userEvent.click(screen.getByRole('button', { name: 'Scripted' }));
    expect(onFacetChange).not.toHaveBeenCalled();
  });
});
