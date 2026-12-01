import { act, renderHook } from '@testing-library/react';
import { SEARCH_DEBOUNCE_MS, useDebouncedSearch } from '../useDebouncedSearch';

describe('useDebouncedSearch', () => {
  beforeEach(() => jest.useFakeTimers());
  afterEach(() => jest.useRealTimers());

  it('sends the term once typing pauses, not each keystroke', () => {
    const { result, rerender } = renderHook(
      ({ value }) => useDebouncedSearch(value),
      { initialProps: { value: '' } }
    );
    for (const typed of ['tr', 'tra', 'trav', 'travel']) {
      rerender({ value: typed });
      act(() => jest.advanceTimersByTime(SEARCH_DEBOUNCE_MS - 50));
      expect(result.current).toBe('');
    }
    act(() => jest.advanceTimersByTime(50));
    expect(result.current).toBe('travel');
  });

  it('searches nothing for a one-letter term', () => {
    const { result } = renderHook(() => useDebouncedSearch('t'));
    act(() => jest.advanceTimersByTime(SEARCH_DEBOUNCE_MS));
    expect(result.current).toBe('');
  });

  it('applies clearing at once', () => {
    const { result, rerender } = renderHook(
      ({ value }) => useDebouncedSearch(value),
      { initialProps: { value: 'refund' } }
    );
    expect(result.current).toBe('refund');
    rerender({ value: '' });
    expect(result.current).toBe('');
  });
});
