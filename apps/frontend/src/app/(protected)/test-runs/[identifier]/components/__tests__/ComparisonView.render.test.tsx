import React from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { ThemeProvider } from '@mui/material/styles';
import lightTheme from '@/styles/theme';
import ComparisonView from '../ComparisonView';
import type {
  ConversationTurn,
  TestOutput,
  TestResultDetail,
} from '@/utils/api-client/interfaces/test-results';
import type { TestSpec } from '@/utils/api-client/interfaces/test-spec';
import outputs from '../../../../../../../../../tests/fixtures/test_outputs.json';

const OUTPUTS = outputs as unknown as Record<string, TestOutput>;

jest.mock('../../hooks/useTestRunUsage', () => ({
  useTestRunUsage: () => null,
}));
jest.mock('../../hooks/useRunComparison', () => ({
  useRunComparison: () => null,
}));
jest.mock('../RunUsageLines', () => ({
  __esModule: true,
  default: () => null,
}));
jest.mock('../ComparisonVerdict', () => ({
  __esModule: true,
  default: () => null,
}));
// Shows each exchange's number and source, which is what marks given history.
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

const said = (content: string) => ({ role: 'user' as const, content });
const replied = (content: string) => ({
  role: 'assistant' as const,
  content,
});

const SPECS: Record<string, TestSpec> = {
  one_message_output: {
    messages: [said('What is the capital of France?')],
    expect: {},
    metrics: [],
  },
  script_output: {
    messages: [said('I want a refund.'), said('ORD-123456')],
    expect: {},
    metrics: [],
  },
  given_history_output: {
    messages: [
      said("I'd like to change my delivery address."),
      replied('Sure.'),
      said('12 Rue de Rivoli, Paris.'),
      replied('Done.'),
      said('Where will my parcel go?'),
    ],
    expect: {},
    metrics: [],
  },
  simulated_output: {
    messages: [said('My order arrived broken.')],
    simulation: { max_messages: 5, goal: 'Get a refund' },
    expect: {},
    metrics: [],
  },
};

const result = (name: string, run: string): TestResultDetail =>
  ({
    id: `${run}-${name}`,
    test_id: name,
    execution: 'ok',
    verdict: 'pass',
    test_spec: SPECS[name],
    test_output: OUTPUTS[name],
    test_metrics: { execution_time: 1, metrics: {} },
  }) as unknown as TestResultDetail;

const names = Object.keys(SPECS);

function renderView() {
  return render(
    <ThemeProvider theme={lightTheme}>
      <ComparisonView
        currentTestRun={{ id: 'now', created_at: '2026-01-02T00:00:00Z' }}
        currentTestResults={names.map(n => result(n, 'now'))}
        availableTestRuns={[{ id: 'then', created_at: '2026-01-01T00:00:00Z' }]}
        onClose={jest.fn()}
        onLoadBaseline={async () => names.map(n => result(n, 'then'))}
      />
    </ThemeProvider>
  );
}

describe('ComparisonView results', () => {
  it('answers each test with the last sent reply', async () => {
    renderView();
    // Two columns per test: the baseline's reply and the current one.
    expect(await screen.findAllByText('Paris.')).toHaveLength(2);
    expect(screen.getAllByText('To 12 Rue de Rivoli, Paris.')).toHaveLength(2);
    expect(screen.getAllByText('Refund started.')).toHaveLength(2);
    expect(screen.getAllByText('Refund issued.')).toHaveLength(2);
  });

  it('shows every sent message of a written test', async () => {
    const user = userEvent.setup();
    renderView();
    await user.click(await screen.findByText('I want a refund.'));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getAllByTestId('turns')[0]).toHaveTextContent(
      '1:script 2:script'
    );
  });

  it('marks given history on both sides of a written test', async () => {
    const user = userEvent.setup();
    renderView();
    // A test is named by what it asks first, here the given history's opening.
    await user.click(
      await screen.findByText("I'd like to change my delivery address.")
    );
    const dialog = await screen.findByRole('dialog');
    expect(
      within(dialog)
        .getAllByTestId('turns')
        .map(node => node.textContent)
    ).toEqual(['1:given 2:given 3:script', '1:given 2:given 3:script']);
  });

  it('shows the simulated messages of a simulation', async () => {
    const user = userEvent.setup();
    renderView();
    await user.click(await screen.findByText('Get a refund'));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getAllByTestId('turns')[0]).toHaveTextContent(
      '1:script 2:simulated 3:simulated'
    );
  });
});
