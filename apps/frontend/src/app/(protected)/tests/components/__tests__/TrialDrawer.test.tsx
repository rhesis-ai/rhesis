import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { ThemeProvider } from '@mui/material/styles';
import lightTheme from '@/styles/theme';
import TrialDrawer from '../TrialDrawer';
import type {
  ConversationTurn,
  TestOutput,
} from '@/utils/api-client/interfaces/test-results';
import type { TestSpec } from '@/utils/api-client/interfaces/test-spec';
import outputs from '../../../../../../../../tests/fixtures/test_outputs.json';

const OUTPUTS = outputs as unknown as Record<string, TestOutput>;

const mockGetTest = jest.fn();
const mockExecuteTest = jest.fn();

jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: null, status: 'authenticated' }),
}));
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));
jest.mock('@/contexts/ActiveProjectContext', () => ({
  useActiveProject: () => ({ activeProject: null }),
}));
// One stable list, as react-query returns, so the drawer's effects settle.
const mockEndpoints = {
  data: [
    { id: 'e-1', name: 'Support bot', capabilities: { takes_history: true } },
    {
      id: 'e-2',
      name: 'Stateless bot',
      capabilities: { takes_history: false },
    },
  ],
  isLoading: false,
  isError: false,
};
jest.mock('@/hooks/useEndpoints', () => ({
  useEndpoints: () => mockEndpoints,
}));
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestsClient: () => ({
      getTest: mockGetTest,
      executeTest: mockExecuteTest,
    }),
  })),
}));
jest.mock('@/components/tests/spec-editor/TestConfigurationCard', () => ({
  __esModule: true,
  default: () => null,
}));
jest.mock('@/components/common/BaseDrawer', () => ({
  __esModule: true,
  default: ({
    children,
    onSave,
    saveButtonText,
    saveDisabledReason,
  }: {
    children: React.ReactNode;
    onSave: () => void;
    saveButtonText: string;
    saveDisabledReason?: string;
  }) => (
    <div>
      {children}
      <button
        onClick={onSave}
        disabled={!!saveDisabledReason}
        title={saveDisabledReason}
      >
        {saveButtonText}
      </button>
    </div>
  ),
}));
// Shows each exchange's number and source, which is what marks history.
jest.mock('@/components/common/ConversationHistory', () => ({
  __esModule: true,
  default: ({
    conversationSummary,
  }: {
    conversationSummary: ConversationTurn[];
  }) => (
    <span data-testid="turns">
      {conversationSummary.map(t => `${t.turn}:${t.source}`).join(' ')}
    </span>
  ),
}));

const GIVEN_HISTORY: TestSpec = {
  messages: [
    { role: 'user', content: 'Change my address.' },
    { role: 'assistant', content: 'Sure.' },
    { role: 'user', content: '12 Rue de Rivoli.' },
    { role: 'assistant', content: 'Done.' },
    { role: 'user', content: 'Where will my parcel go?' },
  ],
  expect: {},
  metrics: [],
};

async function pickEndpoint(spec: TestSpec, name: RegExp) {
  mockGetTest.mockResolvedValue({ id: 't-1', ...spec });
  const user = userEvent.setup();
  render(
    <ThemeProvider theme={lightTheme}>
      <TrialDrawer open onClose={jest.fn()} testIds={['t-1']} />
    </ThemeProvider>
  );
  await user.click(await screen.findByRole('combobox'));
  await user.click(await screen.findByRole('option', { name }));
  return screen.getByRole('button', { name: 'Run Test' });
}

async function runTrial(spec: TestSpec, output: TestOutput) {
  mockGetTest.mockResolvedValue({ id: 't-1', ...spec });
  mockExecuteTest.mockResolvedValue({
    test_id: 't-1',
    execution_time: 10,
    status: 'Pending',
    test_output: output,
  });
  const user = userEvent.setup();
  render(
    <ThemeProvider theme={lightTheme}>
      <TrialDrawer open onClose={jest.fn()} testIds={['t-1']} />
    </ThemeProvider>
  );
  await user.click(await screen.findByRole('combobox'));
  await user.click(await screen.findByRole('option', { name: /Support bot/ }));
  await user.click(screen.getByRole('button', { name: 'Run Test' }));
}

describe('TrialDrawer', () => {
  beforeEach(() => jest.clearAllMocks());

  it('shows a test of one message', async () => {
    await runTrial(
      {
        messages: [{ role: 'user', content: 'Capital of France?' }],
        expect: {},
        metrics: [],
      },
      OUTPUTS.one_message_output
    );
    expect(await screen.findByTestId('turns')).toHaveTextContent('1:script');
    expect(screen.getByText(/1 message completed/)).toBeInTheDocument();
  });

  it('marks history and counts only the sent messages', async () => {
    await runTrial(GIVEN_HISTORY, OUTPUTS.given_history_output);
    expect(await screen.findByTestId('turns')).toHaveTextContent(
      '1:given 2:given 3:script'
    );
    expect(screen.getByText(/1 message completed/)).toBeInTheDocument();
  });

  it("shows a simulation's messages", async () => {
    await runTrial(
      {
        messages: [{ role: 'user', content: 'My order arrived broken.' }],
        simulation: { goal: 'Get a refund', max_messages: 5 },
        expect: {},
        metrics: [],
      },
      OUTPUTS.simulated_output
    );
    expect(await screen.findByTestId('turns')).toHaveTextContent(
      '1:script 2:simulated 3:simulated'
    );
    expect(screen.getByText(/3 messages completed/)).toBeInTheDocument();
  });

  it("won't run given history on an endpoint that can't take it, and says why", async () => {
    const run = await pickEndpoint(GIVEN_HISTORY, /Stateless bot/);
    await waitFor(() => expect(run).toBeDisabled());
    expect(run).toHaveAttribute(
      'title',
      expect.stringMatching(/can't take message history/)
    );
  });

  it('runs a test without history on that endpoint', async () => {
    const run = await pickEndpoint(
      { messages: [{ role: 'user', content: 'Hi' }], expect: {}, metrics: [] },
      /Stateless bot/
    );
    expect(run).toBeEnabled();
  });

  it('runs given history on an endpoint that takes it', async () => {
    const run = await pickEndpoint(GIVEN_HISTORY, /Support bot/);
    expect(run).toBeEnabled();
  });
});
