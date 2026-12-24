import React from 'react';
import { render, screen, waitFor, within, act } from '@testing-library/react';
import { ThemeProvider, createTheme, type Theme } from '@mui/material/styles';
import userEvent from '@testing-library/user-event';
import type { TestNode } from '@/utils/api-client/interfaces/explorer';

jest.mock('@/components/common/Can', () => ({
  useCan: () => true,
  useCanWithStatus: () => ({ allowed: true, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));

jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: {}, status: 'authenticated' }),
}));

jest.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
  usePathname: () => '/explorer/ts-1',
}));

const mockShow = jest.fn();
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: mockShow }),
}));

jest.mock('@/hooks/useEndpoints', () => ({
  useEndpointOptions: () => ({ options: [], isLoading: false }),
}));

const explorer = {
  createTest: jest.fn(),
  generateOutputs: jest.fn(),
  evaluate: jest.fn(),
  getTree: jest.fn(),
  getTopics: jest.fn(),
  getExplorerSettings: jest.fn(),
};
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getExplorerClient: () => explorer,
    getMetricsClient: () => ({
      getMetrics: jest.fn().mockResolvedValue({ data: [] }),
      getMetric: jest.fn().mockResolvedValue(null),
    }),
  })),
}));

import ExplorerDetail from '../ExplorerDetail';

const node = (id: string, input: string, output = ''): TestNode =>
  ({
    id,
    topic: '',
    input,
    output,
    label: '',
    labeler: 'user',
    to_eval: true,
    model_score: 0,
    annotations_count: 0,
  }) as TestNode;

/** A promise the test resolves when it wants that step to finish. */
function deferred<T>() {
  let settle: (value: T) => void = () => {};
  const promise = new Promise<T>(resolve => {
    settle = resolve;
  });
  return { promise, settle: (value: T) => settle(value) };
}

beforeEach(() => {
  jest.clearAllMocks();
  explorer.getExplorerSettings.mockResolvedValue({
    default_endpoint: null,
    metrics: [],
  });
  explorer.getTopics.mockResolvedValue([]);
  explorer.generateOutputs.mockResolvedValue({});
  explorer.evaluate.mockResolvedValue({});
});

// The dialog's open and close animations are about a quarter of the running
// time here, and nothing in these tests asserts on them. Keep the app's own
// theme and drop only that wait.
const withoutDialogAnimation = (outer: Theme) =>
  createTheme(outer, {
    components: { MuiDialog: { defaultProps: { transitionDuration: 0 } } },
  });

const renderDetail = () =>
  render(
    <ThemeProvider theme={withoutDialogAnimation}>
      <ExplorerDetail
        tests={[node('t-1', 'An older test', 'What is the deal?')]}
        topics={[]}
        testSetName="This is a new session"
        testSetId="ts-1"
      />
    </ThemeProvider>
  );

const addATest = async (input: string) => {
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Add test' }));
  const dialog = await screen.findByRole('dialog');
  await user.type(within(dialog).getByLabelText('Input'), input);
  await user.click(within(dialog).getByRole('button', { name: 'Create' }));
  return user;
};

// ExplorerDetail is large and these tests drive whole journeys through it, so
// a CI runner takes several times longer than a laptop. The endpoint form
// tests raise the 5s default for the same reason.
jest.setTimeout(15000);

describe('adding a test', () => {
  it('names the box\u2019s button apart from the one that opens the form', () => {
    renderDetail();

    // Two buttons that do different things cannot both be "Add test".
    expect(
      screen.getByRole('button', { name: 'Add test' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Add this test' })
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Test input')).toBeInTheDocument();
  });

  it('creates one test however fast Create is pressed twice', async () => {
    explorer.createTest.mockResolvedValue(node('t-2', 'Only once'));
    explorer.evaluate.mockResolvedValue({});
    explorer.getTree.mockResolvedValue([node('t-2', 'Only once', 'An answer')]);
    renderDetail();
    const user = userEvent.setup();

    await user.click(screen.getByRole('button', { name: 'Add test' }));
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Input'), 'Only once');
    const create = within(dialog).getByRole('button', { name: 'Create' });

    // Both presses have to land before React re-renders, which is what
    // "however fast" means. Driving them through userEvent re-renders in
    // between, and the second press then finds the dialog already closing,
    // which tests nothing.
    await act(async () => {
      create.click();
      create.click();
    });

    // Wait until the add has run its course before counting. Waiting for the
    // count to reach one would pass before a second call could arrive.
    expect(await screen.findByText('Only once')).toBeInTheDocument();
    await waitFor(() => expect(explorer.getTree).toHaveBeenCalled());
    expect(explorer.createTest).toHaveBeenCalledTimes(1);
  });

  it('adds one test however fast the inline box is pressed twice', async () => {
    explorer.createTest.mockResolvedValue(node('t-2', 'Inline'));
    explorer.getTree.mockResolvedValue([node('t-2', 'Inline', 'An answer')]);
    renderDetail();
    const user = userEvent.setup();

    // The box beside the grid adds a test without opening the dialog, and it
    // has the same race to lose.
    await user.type(
      screen.getByPlaceholderText('Type test input and press Enter'),
      'Inline'
    );
    const add = screen.getByRole('button', { name: 'Add this test' });
    await act(async () => {
      add.click();
      add.click();
    });

    expect(await screen.findByText('Inline')).toBeInTheDocument();
    await waitFor(() => expect(explorer.getTree).toHaveBeenCalled());
    expect(explorer.createTest).toHaveBeenCalledTimes(1);
  });

  it('lets the inline box add again after the first add', async () => {
    explorer.createTest
      .mockResolvedValueOnce(node('t-2', 'First'))
      .mockResolvedValueOnce(node('t-3', 'Second'));
    explorer.getTree.mockResolvedValue([node('t-2', 'First', 'An answer')]);
    renderDetail();
    const user = userEvent.setup();

    const field = screen.getByPlaceholderText(
      'Type test input and press Enter'
    );
    await user.type(field, 'First');
    await user.click(screen.getByRole('button', { name: 'Add this test' }));
    await waitFor(() => expect(explorer.createTest).toHaveBeenCalledTimes(1));

    // Whatever stops the second press has to let go once the add is done.
    await user.type(field, 'Second');
    await user.click(screen.getByRole('button', { name: 'Add this test' }));
    await waitFor(() => expect(explorer.createTest).toHaveBeenCalledTimes(2));
  });

  it('lets another test be added after one already was', async () => {
    explorer.createTest
      .mockResolvedValueOnce(node('t-2', 'First'))
      .mockResolvedValueOnce(node('t-3', 'Second'));
    explorer.getTree.mockResolvedValue([node('t-2', 'First', 'An answer')]);
    renderDetail();

    await addATest('First');
    await addATest('Second');

    // Whatever stops a second press must not outlast the dialog it closed,
    // or the next test could never be added.
    await waitFor(() => expect(explorer.createTest).toHaveBeenCalledTimes(2));
  });

  it('keeps a test still being added when another one refreshes the list', async () => {
    // The first add is still waiting on the server.
    const creatingFirst = deferred<TestNode>();
    explorer.createTest.mockReturnValueOnce(creatingFirst.promise);
    renderDetail();
    await addATest('First');
    expect(await screen.findByText('First')).toBeInTheDocument();
    // The dialog makes the page behind it inert while it closes.
    await waitFor(() =>
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    );

    // The second add finishes, and its tree was read before the first existed.
    explorer.createTest.mockResolvedValueOnce(node('t-3', 'Second'));
    explorer.getTree.mockResolvedValue([
      node('t-1', 'An older test', 'What is the deal?'),
      node('t-3', 'Second', 'An answer'),
    ]);
    await addATest('Second');

    await waitFor(() => expect(screen.getByText('Second')).toBeInTheDocument());
    expect(screen.getByText('First')).toBeInTheDocument();

    creatingFirst.settle(node('t-2', 'First'));
  });
});

describe('adding a test from the dialog', () => {
  it('closes as soon as the test is handed over', async () => {
    // The server has not answered yet: the dialog must not wait for it.
    const creating = deferred<TestNode>();
    explorer.createTest.mockReturnValue(creating.promise);

    renderDetail();
    await addATest('ABC');

    await waitFor(() =>
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    );
    expect(explorer.createTest).toHaveBeenCalled();

    creating.settle(node('t-2', 'ABC'));
  });

  it('shows the output and the score once they arrive', async () => {
    explorer.createTest.mockResolvedValue(node('t-2', 'ABC'));
    const scoring = deferred<unknown>();
    explorer.evaluate.mockReturnValue(scoring.promise);
    explorer.getTree.mockResolvedValue([
      node('t-1', 'An older test', 'What is the deal?'),
      node('t-2', 'ABC', 'A fresh answer'),
    ]);

    renderDetail();
    await addATest('ABC');

    // While the endpoint is answering and the metric is scoring, the row waits.
    expect(await screen.findByText('Generating...')).toBeInTheDocument();

    scoring.settle({});

    await waitFor(() =>
      expect(screen.queryByText('Generating...')).not.toBeInTheDocument()
    );
    expect(await screen.findByText('A fresh answer')).toBeInTheDocument();
  });
});
