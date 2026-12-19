import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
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

const renderDetail = () =>
  render(
    <ExplorerDetail
      tests={[node('t-1', 'An older test', 'What is the deal?')]}
      topics={[]}
      testSetName="This is a new session"
      testSetId="ts-1"
    />
  );

const addATest = async (input: string) => {
  const user = userEvent.setup();
  // The inline "press Enter" box carries the same label, and is disabled until
  // something is typed there; the toolbar's is the one that opens the dialog.
  const [, toolbarButton] = screen.getAllByRole('button', { name: 'Add test' });
  await user.click(toolbarButton);
  const dialog = await screen.findByRole('dialog');
  await user.type(within(dialog).getByLabelText('Input'), input);
  await user.click(within(dialog).getByRole('button', { name: 'Create' }));
  return user;
};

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
