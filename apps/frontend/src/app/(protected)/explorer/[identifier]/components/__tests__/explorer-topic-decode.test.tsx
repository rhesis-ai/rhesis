import React from 'react';
import { render, screen } from '@testing-library/react';
import { ThemeProvider, createTheme, type Theme } from '@mui/material/styles';
import userEvent from '@testing-library/user-event';
import type { TestNode, Topic } from '@/utils/api-client/interfaces/explorer';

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

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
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

const makeTest = (id: string, topic: string): TestNode =>
  ({
    id,
    topic,
    input: `Input for ${id}`,
    output: '',
    label: '',
    labeler: 'user',
    to_eval: true,
    model_score: 0,
    annotations_count: 0,
  }) as TestNode;

beforeEach(() => {
  jest.clearAllMocks();
  explorer.getExplorerSettings.mockResolvedValue({
    default_endpoint: null,
    metrics: [],
  });
  explorer.getTopics.mockResolvedValue([]);
});

const withoutDialogAnimation = (outer: Theme) =>
  createTheme(outer, {
    components: { MuiDialog: { defaultProps: { transitionDuration: 0 } } },
  });

jest.setTimeout(15000);

describe('ExplorerDetail topic URI decoding', () => {
  it('renders topics with literal percent signs without throwing URIError', async () => {
    const topics: Topic[] = [
      {
        path: '100% safe',
        name: '100% safe',
        parent_path: null,
        depth: 0,
        display_name: '100% safe',
        display_path: '100% safe',
        has_direct_tests: true,
        has_subtopics: false,
      },
    ];
    const tests: TestNode[] = [
      makeTest('t-1', '100% safe'),
      makeTest('t-2', 'pricing/50% off'),
    ];

    render(
      <ThemeProvider theme={withoutDialogAnimation}>
        <ExplorerDetail
          tests={tests}
          topics={topics}
          testSetName="Percent topics"
          testSetId="ts-1"
        />
      </ThemeProvider>
    );

    const topicItem = screen.getByText('100% safe', { selector: 'p' });
    expect(topicItem).toBeInTheDocument();
    expect(screen.getByText('pricing', { selector: 'p' })).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(topicItem);
    expect(
      screen.getByRole('button', { name: 'Add topic under 100% safe' })
    ).toBeInTheDocument();
  });

  it('decodes valid percent-encoded topic segments including %25 without crashing', () => {
    const tests: TestNode[] = [
      makeTest('t-1', 'billing%20issues'),
      makeTest('t-2', '100%25'),
    ];

    render(
      <ThemeProvider theme={withoutDialogAnimation}>
        <ExplorerDetail
          tests={tests}
          topics={[]}
          testSetName="Encoded topics"
          testSetId="ts-1"
        />
      </ThemeProvider>
    );

    expect(screen.getByText('billing issues')).toBeInTheDocument();
    expect(screen.getByText('100%')).toBeInTheDocument();
  });
});
