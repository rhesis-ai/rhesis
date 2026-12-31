import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import TestInputScreen from '../TestInputScreen';
import {
  GENERATION_SIMULATIONS_DESCRIPTIONS,
  GenerationSimulations,
} from '@/constants/generation-simulations';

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

describe('TestInputScreen simulations choice', () => {
  it('offers messages only, with a simulation and a mix', () => {
    renderScreen({ onSimulationsChange: jest.fn() });
    const group = screen.getByRole('group', { name: 'What to generate' });
    expect(group).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Written turns only' })
    ).toHaveAttribute('aria-pressed', 'true');
    expect(
      screen.getByRole('button', { name: 'With a simulation' })
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'A mix' })).toBeInTheDocument();
    expect(
      screen.queryByRole('button', {
        name: /single-turn|multi-turn|scripted|simulated|questions|conversations/i,
      })
    ).not.toBeInTheDocument();
  });

  it('reports the chosen simulations', async () => {
    const onSimulationsChange = jest.fn();
    renderScreen({ onSimulationsChange });
    await userEvent.click(screen.getByRole('button', { name: 'A mix' }));
    expect(onSimulationsChange).toHaveBeenCalledWith(
      GenerationSimulations.MIXED
    );
  });

  it('describes the current choice', () => {
    renderScreen({
      simulations: GenerationSimulations.ALL,
      onSimulationsChange: jest.fn(),
    });
    expect(
      screen.getByText(
        GENERATION_SIMULATIONS_DESCRIPTIONS[GenerationSimulations.ALL]
      )
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'With a simulation' })
    ).toHaveAttribute('aria-pressed', 'true');
  });

  it('ignores a click on the already selected option', async () => {
    const onSimulationsChange = jest.fn();
    renderScreen({
      simulations: GenerationSimulations.NONE,
      onSimulationsChange,
    });
    await userEvent.click(
      screen.getByRole('button', { name: 'Written turns only' })
    );
    expect(onSimulationsChange).not.toHaveBeenCalled();
  });
});
