import { renderHook, act, waitFor } from '@testing-library/react';
import { pageFromParam, usePaginatedList } from '../usePaginatedList';

let mockSearch = '';
jest.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(mockSearch),
}));

const mockUseSession = jest.fn();
jest.mock('next-auth/react', () => ({
  useSession: () => mockUseSession(),
}));

describe('usePaginatedList with server-prefetched data', () => {
  beforeEach(() => {
    mockUseSession.mockReset();
  });

  it('does not refetch (or flip isLoading) when the session and auth gate settle', async () => {
    const fetchPage = jest.fn();
    mockUseSession.mockReturnValue({ status: 'loading' });
    let enabled = false;

    const { result, rerender } = renderHook(() =>
      usePaginatedList<{ id: string }>({
        fetchPage,
        filterFingerprint: 'fp',
        initialData: [],
        initialTotalCount: 0,
        enabled,
      })
    );
    expect(result.current.isLoading).toBe(false);

    mockUseSession.mockReturnValue({ status: 'authenticated' });
    enabled = true;
    rerender();

    await act(async () => {});
    expect(fetchPage).not.toHaveBeenCalled();
    expect(result.current.isLoading).toBe(false);
    expect(result.current.totalCount).toBe(0);
  });

  it('still fetches once the filters change', async () => {
    const fetchPage = jest.fn().mockResolvedValue({
      data: [{ id: '1' }],
      pagination: { totalCount: 1 },
    });
    mockUseSession.mockReturnValue({ status: 'authenticated' });
    let fingerprint = 'fp';

    const { result, rerender } = renderHook(() =>
      usePaginatedList<{ id: string }>({
        fetchPage,
        filterFingerprint: fingerprint,
        initialData: [],
        initialTotalCount: 0,
      })
    );
    expect(fetchPage).not.toHaveBeenCalled();

    fingerprint = 'fp2';
    rerender();

    await waitFor(() => expect(result.current.totalCount).toBe(1));
    expect(fetchPage).toHaveBeenCalledTimes(1);
  });

  it('fetches only page 0 when the filters change on a later page', async () => {
    const fetchPage = jest.fn().mockResolvedValue({
      data: [{ id: '1' }],
      pagination: { totalCount: 100 },
    });
    mockUseSession.mockReturnValue({ status: 'authenticated' });
    let fingerprint = 'fp';

    const { result, rerender } = renderHook(() =>
      usePaginatedList<{ id: string }>({
        fetchPage,
        filterFingerprint: fingerprint,
        initialData: [],
        initialTotalCount: 100,
        defaultPageSize: 10,
      })
    );

    act(() => result.current.onPageChange(2));
    await waitFor(() => expect(fetchPage).toHaveBeenCalledTimes(1));
    expect(fetchPage).toHaveBeenLastCalledWith({ skip: 20, limit: 10 });

    fingerprint = 'fp2';
    rerender();

    await waitFor(() => expect(result.current.page).toBe(0));
    await act(async () => {});
    expect(fetchPage.mock.calls.slice(1)).toEqual([[{ skip: 0, limit: 10 }]]);
  });
});

describe('usePaginatedList with the page in the URL', () => {
  const page = (id: string) => ({
    data: [{ id }],
    pagination: { totalCount: 100 },
  });

  beforeEach(() => {
    mockUseSession.mockReturnValue({ status: 'authenticated' });
    window.history.replaceState(null, '', '/tests');
    mockSearch = '';
  });

  it('reads 1-based pages and ignores invalid ones', () => {
    expect(pageFromParam('5')).toBe(4);
    expect(pageFromParam('1')).toBe(0);
    expect(pageFromParam('0')).toBe(0);
    expect(pageFromParam('abc')).toBe(0);
    expect(pageFromParam('2.5')).toBe(0);
    expect(pageFromParam(null)).toBe(0);
  });

  it('starts on the URL page and fetches it instead of the prefetched first page', async () => {
    mockSearch = 'page=5';
    window.history.replaceState(null, '', '/tests?page=5');
    const fetchPage = jest.fn().mockResolvedValue(page('p5'));

    const { result } = renderHook(() =>
      usePaginatedList<{ id: string }>({
        fetchPage,
        filterFingerprint: 'fp',
        initialData: [{ id: 'p1' }],
        initialTotalCount: 100,
        defaultPageSize: 10,
        pageParam: 'page',
      })
    );

    expect(result.current.page).toBe(4);
    expect(result.current.data).toEqual([]);
    await waitFor(() => expect(result.current.data).toEqual([{ id: 'p5' }]));
    expect(fetchPage).toHaveBeenCalledWith({ skip: 40, limit: 10 });
    expect(window.location.search).toBe('?page=5');
  });

  it('writes the page to the URL and drops it on page 1', async () => {
    window.history.replaceState(null, '', '/tests?tab=all');
    const fetchPage = jest.fn().mockResolvedValue(page('x'));
    let fingerprint = 'fp';

    const { result, rerender } = renderHook(() =>
      usePaginatedList<{ id: string }>({
        fetchPage,
        filterFingerprint: fingerprint,
        initialData: [],
        initialTotalCount: 100,
        defaultPageSize: 10,
        pageParam: 'page',
      })
    );

    act(() => result.current.onPageChange(2));
    await waitFor(() => expect(window.location.search).toBe('?tab=all&page=3'));

    fingerprint = 'fp2';
    rerender();
    await waitFor(() => expect(window.location.search).toBe('?tab=all'));
  });

  it('leaves the URL alone without a pageParam', async () => {
    const fetchPage = jest.fn().mockResolvedValue(page('x'));
    const { result } = renderHook(() =>
      usePaginatedList<{ id: string }>({
        fetchPage,
        filterFingerprint: 'fp',
        initialData: [],
        initialTotalCount: 100,
        defaultPageSize: 10,
      })
    );

    act(() => result.current.onPageChange(2));
    await waitFor(() => expect(fetchPage).toHaveBeenCalled());
    expect(window.location.search).toBe('');
  });
});
