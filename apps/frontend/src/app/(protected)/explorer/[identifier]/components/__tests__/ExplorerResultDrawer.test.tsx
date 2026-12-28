import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import ExplorerResultDrawer from '../ExplorerResultDrawer';
import type { ExplorerResult } from '@/utils/api-client/interfaces/explorer';

const mockGetTestResult = jest.fn();

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestResultsClient: () => ({ getTestResult: mockGetTestResult }),
  })),
}));

jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { id: 'u' } }, status: 'authenticated' }),
}));

// The run's drawer is covered on its own; this shows what Explorer hands it.
jest.mock(
  '@/app/(protected)/test-runs/[identifier]/components/TestResultDrawer',
  () => ({
    __esModule: true,
    default: ({
      loading,
      error,
      test,
    }: {
      loading: boolean;
      error: string | null;
      test: { id: string } | null;
    }) => (
      <section aria-label="Result">
        {loading && <p>Loading</p>}
        {error && <p role="alert">{error}</p>}
        {test && <p>{test.id}</p>}
      </section>
    ),
  })
);

const RESULT = {
  id: 'result-1',
  test_run_id: 'run-1',
  status: 'Pass',
  reply: 'Hi',
  sent_messages: 1,
  error: null,
  metrics: {},
  annotated: false,
} as ExplorerResult;

describe('ExplorerResultDrawer', () => {
  beforeEach(() => jest.clearAllMocks());

  it('shows the result once it loads', async () => {
    mockGetTestResult.mockResolvedValue({ id: 'result-1' });
    render(
      <ExplorerResultDrawer
        result={RESULT}
        onClose={jest.fn()}
        onChanged={jest.fn()}
      />
    );
    expect(await screen.findByText('result-1')).toBeInTheDocument();
    expect(screen.queryByText('Loading')).not.toBeInTheDocument();
  });

  it('says so when the result fails to load, instead of loading forever', async () => {
    mockGetTestResult.mockRejectedValue(new Error('gone'));
    const { baseElement } = render(
      <ExplorerResultDrawer
        result={RESULT}
        onClose={jest.fn()}
        onChanged={jest.fn()}
      />
    );
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The result could not be loaded.'
    );
    expect(screen.queryByText('Loading')).not.toBeInTheDocument();
    expect(await axe(baseElement)).toHaveNoViolations();
  });
});
