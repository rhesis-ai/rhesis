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
      {conversationSummary.length} exchanges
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
    messages: [
      { role: 'user', content: 'I booked flight LH400' },
      { role: 'user', content: 'Can I change it?' },
    ],
    simulation: null,
    expect: { replies: [{}, { response: 'Change options' }] },
  },
};

const simulated: TestSample = {
  ...base,
  id: 'c',
  spec: {
    messages: [],
    simulation: {
      goal: 'Get a refund',
      instructions: 'Push twice',
      max_messages: 4,
    },
    expect: {},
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
  it('shows every written message and its expected response', () => {
    renderCard(scripted);
    expect(screen.queryByText('Simulation')).not.toBeInTheDocument();
    expect(screen.getByText('I booked flight LH400')).toBeInTheDocument();
    expect(screen.getByText('Can I change it?')).toBeInTheDocument();
    expect(screen.getByText('Change options')).toBeInTheDocument();
    expect(screen.getByText('Message 2')).toBeInTheDocument();
  });

  it('shows a sample with a simulation by its goal', () => {
    renderCard(simulated);
    expect(screen.getByText('Simulation')).toBeInTheDocument();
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
      '2 exchanges'
    );
    expect(screen.queryByText('I booked flight LH400')).not.toBeInTheDocument();
  });

  it('never calls a sample a question or a conversation', () => {
    const { container } = renderCard(scripted);
    expect(container).not.toHaveTextContent(/question|conversation/i);
  });
});
