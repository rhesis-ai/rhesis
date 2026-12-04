'use client';

import * as React from 'react';
import { useSession } from 'next-auth/react';
import { useSearchParams } from 'next/navigation';
import type { PaginatedResponse } from '@/utils/api-client/interfaces/pagination';
import { isAuthenticated, isSessionLoading } from './useIsAuthenticated';

export interface UsePaginatedListOptions<T> {
  /** Fetches one page for the given offset/size. Should close over any active filters. */
  fetchPage: (params: {
    skip: number;
    limit: number;
  }) => Promise<PaginatedResponse<T>>;
  /**
   * Stable string capturing all active filter state. Changing it resets the
   * page to 0 and triggers a re-fetch, same as changing `page`/`rowsPerPage`.
   */
  filterFingerprint: string;
  /** Server-fetched first page, when present skips the initial client fetch. */
  initialData?: T[];
  initialTotalCount?: number;
  defaultPageSize?: number;
  /**
   * Gates fetching, e.g. `!permsLoading && canRead`. Defaults to `true`.
   * While `false`, no request is issued and `isLoading` is cleared -- use
   * this so a user who will render `<AccessDenied />` never triggers a
   * list request (and resulting 403 + error toast) in the first place.
   */
  enabled?: boolean;
  /**
   * Called with each successful page's data, in addition to `data` being
   * updated. Use this to accumulate filter-dropdown options or other
   * derived state that shouldn't reset every fetch.
   */
  onData?: (data: T[]) => void;
  /** Called with the raw error on fetch failure, e.g. to show a toast. */
  onError?: (error: unknown) => void;
  /**
   * Live polling: called with each page's data, returns the delay in ms until
   * the next background refresh, or `false` to stop polling (e.g. Jobs polls
   * while any job is still running). Poll refreshes are silent -- they don't
   * set `isLoading`, so the grid doesn't flash its loading overlay.
   */
  pollMs?: (data: T[]) => number | false;
  /**
   * URL search param that holds the page (1-based), so Back from a detail
   * page returns to it. Leave unset when a page has more than one list.
   */
  pageParam?: string;
}

/** The search param a list page keeps its page in. */
export const LIST_PAGE_PARAM = 'page';

/** The 0-based page a `?page=` value asks for; 0 when missing or invalid. */
export function pageFromParam(value: string | null | undefined): number {
  const page = Number(value);
  return Number.isInteger(page) && page > 1 ? page - 1 : 0;
}

export interface UsePaginatedListResult<T> {
  data: T[];
  setData: React.Dispatch<React.SetStateAction<T[]>>;
  totalCount: number;
  /** Escape hatch for optimistic create/delete: adjust the count shown by pagination controls without a re-fetch. */
  setTotalCount: React.Dispatch<React.SetStateAction<number>>;
  isLoading: boolean;
  error: string | null;
  page: number;
  rowsPerPage: number;
  onPageChange: (page: number) => void;
  onRowsPerPageChange: (size: number) => void;
  refresh: () => void;
}

/**
 * Owns the client-side half of the server-pagination pattern shared by
 * directory-style pages (metrics, requirements, ...): page/rowsPerPage state,
 * resetting to page 0 on filter change, clamping the page when the result
 * set shrinks (e.g. after a delete), and re-fetching on page/filter/refresh
 * changes.
 *
 * Fetches are keyed by a request signature (page, rowsPerPage,
 * filterFingerprint, refreshKey, sessionStatus, enabled) rather than a
 * one-shot "skip the first fetch" flag. With `initialData` the key is
 * pre-filled so the SSR'd page isn't refetched on mount. A fetch cancelled
 * by effect cleanup releases its key again, so React 18 Strict Mode's
 * dev-only double-invoke of mount effects refetches instead of getting
 * stuck behind a cancelled request. `sessionStatus` is part of the key so a
 * run that lands while the session is still `loading` doesn't "claim" the
 * same key a later `authenticated` run would use.
 */
export function usePaginatedList<T>({
  fetchPage,
  filterFingerprint,
  initialData,
  initialTotalCount = 0,
  defaultPageSize = 25,
  enabled = true,
  onData,
  onError,
  pollMs,
  pageParam,
}: UsePaginatedListOptions<T>): UsePaginatedListResult<T> {
  const { status: sessionStatus } = useSession();
  const searchParams = useSearchParams();
  const [initialPage] = React.useState(() =>
    pageParam ? pageFromParam(searchParams?.get(pageParam)) : 0
  );
  // Prefetched data is always the first page, so a later page fetches its own.
  const seedData = initialPage === 0 ? initialData : undefined;

  const [data, setData] = React.useState<T[]>(seedData ?? []);
  const [totalCount, setTotalCount] = React.useState(initialTotalCount);
  const [isLoading, setIsLoading] = React.useState(seedData === undefined);
  const [error, setError] = React.useState<string | null>(null);

  const [page, setPage] = React.useState(initialPage);
  const [rowsPerPage, setRowsPerPage] = React.useState(defaultPageSize);
  const [refreshKey, setRefreshKey] = React.useState(0);
  // Set by the poll timer just before it bumps `refreshKey`, so that one
  // fetch skips the loading flag; cleared as soon as the fetch effect reads it.
  const silentRef = React.useRef(false);

  // Stamped with the state the first real fetch would run under, not the
  // current one: on first client render the session is still `loading` and
  // the auth gate hasn't flipped `enabled`, so keying on those would miss
  // once they settle and trigger a redundant fetch (skeleton flash on empty
  // pages). `page`/`rowsPerPage`/`refreshKey` are still at their initial values here.
  const loadedRequestKeyRef = React.useRef<string | null>(
    seedData !== undefined
      ? `${page}|${rowsPerPage}|${filterFingerprint}|${refreshKey}|authenticated|true`
      : null
  );

  // Reset during render, not in an effect: an effect would let the fetch below
  // fire once at the old page with the new filters before the reset lands.
  const [pageFingerprint, setPageFingerprint] =
    React.useState(filterFingerprint);
  if (pageFingerprint !== filterFingerprint) {
    setPageFingerprint(filterFingerprint);
    setPage(0);
  }

  React.useEffect(() => {
    if (!enabled) {
      // Don't record a request key while disabled: leaves the last real
      // signature in place so the fetch fires as soon as `enabled` flips
      // back to `true`, rather than being treated as already-satisfied.
      setIsLoading(false);
      return;
    }

    const requestKey = `${page}|${rowsPerPage}|${filterFingerprint}|${refreshKey}|${sessionStatus}|${enabled}`;
    if (loadedRequestKeyRef.current === requestKey) {
      return;
    }
    loadedRequestKeyRef.current = requestKey;

    let cancelled = false;
    let settled = false;
    const silent = silentRef.current;
    silentRef.current = false;

    const run = async () => {
      if (!isAuthenticated(sessionStatus)) {
        if (!isSessionLoading(sessionStatus)) {
          setIsLoading(false);
        }
        return;
      }

      try {
        if (!silent) setIsLoading(true);
        setError(null);

        const response = await fetchPage({
          skip: page * rowsPerPage,
          limit: rowsPerPage,
        });

        if (cancelled) return;

        setData(response.data);
        setTotalCount(response.pagination.totalCount);
        onData?.(response.data);
      } catch (err) {
        if (cancelled) return;
        const message =
          err instanceof Error ? err.message : 'An error occurred';
        setError(message);
        onError?.(err);
      } finally {
        if (!cancelled) {
          setIsLoading(false);
        }
      }
    };

    run().finally(() => {
      settled = true;
    });
    return () => {
      cancelled = true;
      // A cancelled in-flight fetch never writes its result, so it must not
      // "claim" this key: otherwise a remount with the same signature (Strict
      // Mode's dev double-invoke, when the gate is already open) would skip
      // the fetch and leave the grid spinning forever.
      if (!settled && loadedRequestKeyRef.current === requestKey) {
        loadedRequestKeyRef.current = null;
      }
    };
    // fetchPage/onData/onError are recreated every render; the request-key
    // check above (not this array) is what governs whether a fetch actually
    // fires, so omitting them here is intentional -- adding them would only
    // cause spurious re-runs on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    page,
    rowsPerPage,
    filterFingerprint,
    refreshKey,
    sessionStatus,
    enabled,
  ]);

  // Re-armed after every fetch (`data` changes identity even on equal
  // content), so polling keeps going as long as `pollMs` returns a delay.
  const pollRef = React.useRef(pollMs);
  pollRef.current = pollMs;
  React.useEffect(() => {
    if (!pollRef.current || !enabled) return;
    const delay = pollRef.current(data);
    if (!delay) return;
    const timer = setTimeout(() => {
      silentRef.current = true;
      setRefreshKey(prev => prev + 1);
    }, delay);
    return () => clearTimeout(timer);
  }, [data, enabled]);

  // Clamp page when the result set shrinks below the current page (e.g. after delete)
  React.useEffect(() => {
    if (totalCount === 0) return;
    const lastPage = Math.max(0, Math.ceil(totalCount / rowsPerPage) - 1);
    if (page > lastPage) {
      setPage(lastPage);
    }
  }, [totalCount, rowsPerPage, page]);

  // Replace, not push: paging shouldn't add Back steps.
  React.useEffect(() => {
    if (!pageParam) return;
    const url = new URL(window.location.href);
    const wanted = page > 0 ? String(page + 1) : null;
    if (url.searchParams.get(pageParam) === wanted) return;
    if (wanted) url.searchParams.set(pageParam, wanted);
    else url.searchParams.delete(pageParam);
    window.history.replaceState(null, '', url);
  }, [page, pageParam]);

  const refresh = React.useCallback(() => {
    setRefreshKey(prev => prev + 1);
  }, []);

  const onPageChange = React.useCallback((newPage: number) => {
    setPage(newPage);
  }, []);

  const onRowsPerPageChange = React.useCallback((newSize: number) => {
    setRowsPerPage(newSize);
    setPage(0);
  }, []);

  return {
    data,
    setData,
    totalCount,
    setTotalCount,
    isLoading,
    error,
    page,
    rowsPerPage,
    onPageChange,
    onRowsPerPageChange,
    refresh,
  };
}
