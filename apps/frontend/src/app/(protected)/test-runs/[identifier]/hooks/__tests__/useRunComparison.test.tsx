import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useRunComparison } from '../useRunComparison';

const getComparison = jest.fn();
const createComparison = jest.fn();
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn(() => ({
    getTestRunsClient: () => ({ getComparison, createComparison }),
  })),
}));
jest.mock('@/contexts/ActiveProjectContext', () => ({
  useActiveProject: () => ({ activeProject: { id: 'p' } }),
}));
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));

it('keeps an explanation with the baseline it was asked for', async () => {
  getComparison.mockImplementation(async (_run, id) => ({ verdict: id }));
  let finish: (value: unknown) => void = () => {};
  createComparison.mockReturnValue(new Promise(done => (finish = done)));
  const client = new QueryClient();
  const { result, rerender } = renderHook(
    ({ baseline }) => useRunComparison('run', baseline),
    {
      initialProps: { baseline: 'a' },
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    }
  );
  await waitFor(() =>
    expect(result.current.comparison).toEqual({ verdict: 'a' })
  );
  act(() => result.current.explain());
  await waitFor(() => expect(result.current.explaining).toBe(true));

  rerender({ baseline: 'b' });
  expect(result.current.explaining).toBe(false);
  await act(async () => finish({ verdict: 'a explained' }));
  await waitFor(() =>
    expect(result.current.comparison).toEqual({ verdict: 'b' })
  );

  rerender({ baseline: 'a' });
  expect(result.current.comparison).toEqual({ verdict: 'a explained' });
});
