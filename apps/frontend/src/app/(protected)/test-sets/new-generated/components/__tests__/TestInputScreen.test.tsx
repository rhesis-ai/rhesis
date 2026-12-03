import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import TestInputScreen from '../TestInputScreen';
import {
  GENERATION_CONTENT_DESCRIPTIONS,
  GenerationContent,
} from '@/constants/generation-content';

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

describe('TestInputScreen content choice', () => {
  it('offers questions, conversations and both', () => {
    renderScreen({ onContentChange: jest.fn() });
    const group = screen.getByRole('group', { name: 'What to generate' });
    expect(group).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Questions' })).toHaveAttribute(
      'aria-pressed',
      'true'
    );
    expect(
      screen.getByRole('button', { name: 'Conversations' })
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Both' })).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /single-turn|multi-turn/i })
    ).not.toBeInTheDocument();
  });

  it('reports the chosen content', async () => {
    const onContentChange = jest.fn();
    renderScreen({ onContentChange });
    await userEvent.click(screen.getByRole('button', { name: 'Both' }));
    expect(onContentChange).toHaveBeenCalledWith(GenerationContent.BOTH);
  });

  it('describes the current choice', () => {
    renderScreen({
      content: GenerationContent.CONVERSATIONS,
      onContentChange: jest.fn(),
    });
    expect(
      screen.getByText(
        GENERATION_CONTENT_DESCRIPTIONS[GenerationContent.CONVERSATIONS]
      )
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Conversations' })
    ).toHaveAttribute('aria-pressed', 'true');
  });

  it('ignores a click on the already selected option', async () => {
    const onContentChange = jest.fn();
    renderScreen({ content: GenerationContent.QUESTIONS, onContentChange });
    await userEvent.click(screen.getByRole('button', { name: 'Questions' }));
    expect(onContentChange).not.toHaveBeenCalled();
  });
});
