import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import TestGenerationInterface from '../TestGenerationInterface';
import { GenerationSimulations } from '@/constants/generation-simulations';
import type { TestSample } from '../shared/types';

const executeTest = jest.fn();

jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: {}, status: 'authenticated' }),
}));

jest.mock('@/hooks/useEndpoints', () => ({
  useEndpoint: () => ({ data: { name: 'Bot', project_id: 'p' } }),
  useProject: () => ({ data: { name: 'Project' } }),
}));

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestsClient: () => ({ executeTest }),
  })),
}));

jest.mock('../shared/EndpointSelector', () => ({
  __esModule: true,
  default: () => null,
}));

jest.mock('@/components/common/ConversationHistory', () => ({
  __esModule: true,
  default: ({
    conversationSummary,
  }: {
    conversationSummary: { reply?: string | null }[];
  }) => <div>{conversationSummary.map(t => t.reply).join(' ')}</div>,
}));

const sample: TestSample = {
  id: 's1',
  spec: {
    messages: [{ role: 'user', content: 'Where is my order?' }],
    simulation: null,
    expect: {},
  },
  requirement: 'Accuracy',
  topic: 'Orders',
  rating: null,
  feedback: '',
};

function renderInterface() {
  return render(
    <TestGenerationInterface
      simulations={GenerationSimulations.NONE}
      configChips={{ requirement: [], topics: [] }}
      testSamples={[sample]}
      chatMessages={[]}
      description=""
      selectedSources={[]}
      selectedEndpointId="e1"
      onChipToggle={jest.fn()}
      onSendMessage={jest.fn()}
      onRateSample={jest.fn()}
      onSampleFeedbackChange={jest.fn()}
      onLoadMoreSamples={jest.fn()}
      onRegenerateSamples={jest.fn()}
      onRegenerate={jest.fn()}
      onBack={jest.fn()}
      onNext={jest.fn()}
      onEndpointChange={jest.fn()}
      onSourceRemove={jest.fn()}
      isGenerating={false}
      isLoadingConfig={false}
      isLoadingSamples={false}
      isLoadingMore={false}
      regeneratingSampleId={null}
    />
  );
}

describe('TestGenerationInterface sample runs', () => {
  beforeEach(() => executeTest.mockReset());

  it('shows a run that failed before any message, and runs it again', async () => {
    executeTest
      .mockResolvedValueOnce({
        execution_time: 0,
        status: 'Error',
        test_output: {
          messages: [],
          stop_reason: 'error',
          error: { kind: 'endpoint', message: 'Endpoint unreachable' },
        },
      })
      .mockResolvedValueOnce({
        execution_time: 0,
        status: 'Pass',
        test_output: {
          messages: [
            {
              role: 'user',
              place: 0,
              source: 'script',
              content: 'Where is my order?',
            },
            {
              role: 'assistant',
              place: 0,
              source: 'script',
              content: 'It ships today',
            },
          ],
          stop_reason: 'script_done',
        },
      });

    renderInterface();
    await userEvent.click(screen.getByRole('button', { name: 'Run' }));
    expect(
      await screen.findByText('Error: Endpoint unreachable')
    ).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Run' }));
    expect(await screen.findByText('It ships today')).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByText(/Endpoint unreachable/)).not.toBeInTheDocument()
    );
    expect(executeTest).toHaveBeenCalledTimes(2);
  });
});
