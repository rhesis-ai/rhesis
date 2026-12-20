import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import TestSampleCard from '../TestSampleCard';
import type { TestSample } from '../types';

jest.mock('@/components/common/ConversationHistory', () => ({
  __esModule: true,
  default: ({
    conversationSummary,
  }: {
    conversationSummary: { turn: number }[];
  }) => (
    <div data-testid="conversation-history">
      {conversationSummary.length} turns
    </div>
  ),
}));

const base = {
  requirement: 'Accuracy',
  topic: 'Bookings',
  rating: null,
  feedback: '',
};

const scripted: TestSample = {
  ...base,
  id: 's',
  spec: {
    turns: [
      { input: 'I booked flight LH400', expect: {} },
      { input: 'Can I change it?', expect: { response: 'Change options' } },
    ],
    simulation: null,
    expect: {},
  },
};

const simulated: TestSample = {
  ...base,
  id: 'c',
  spec: {
    turns: [],
    simulation: { instructions: 'Push twice', max_turns: 4 },
    expect: { goal: 'Get a refund' },
  },
};

function renderCard(sample: TestSample) {
  return render(
    <TestSampleCard
      sample={sample}
      onRate={jest.fn()}
      onFeedbackChange={jest.fn()}
    />
  );
}

describe('TestSampleCard', () => {
  it('shows every written turn and its expected response', () => {
    renderCard(scripted);
    expect(screen.getByText('Scripted')).toBeInTheDocument();
    expect(screen.getByText('I booked flight LH400')).toBeInTheDocument();
    expect(screen.getByText('Can I change it?')).toBeInTheDocument();
    expect(screen.getByText('Change options')).toBeInTheDocument();
    expect(screen.getByText('Turn 2')).toBeInTheDocument();
  });

  it('shows a simulated sample by its goal', () => {
    renderCard(simulated);
    expect(screen.getByText('Simulated')).toBeInTheDocument();
    expect(screen.getByText('Get a refund')).toBeInTheDocument();
  });

  it('draws a run sample with the conversation it had', () => {
    renderCard({
      ...scripted,
      conversation: [
        { index: 0, turn: 1, source: 'script', input: 'a', reply: 'b' },
        { index: 1, turn: 2, source: 'script', input: 'c', reply: 'd' },
      ],
    });
    expect(screen.getByTestId('conversation-history')).toHaveTextContent(
      '2 turns'
    );
    expect(screen.queryByText('I booked flight LH400')).not.toBeInTheDocument();
  });

  it('never calls a sample a question or a conversation', () => {
    const { container } = renderCard(scripted);
    expect(container).not.toHaveTextContent(/question|conversation/i);
  });
});
