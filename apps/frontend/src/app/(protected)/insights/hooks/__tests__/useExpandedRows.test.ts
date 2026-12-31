import { act, renderHook } from '@testing-library/react';
import { useExpandedRows } from '../useExpandedRows';

function setup() {
  const initialProps = { rows: [0, 2], scope: {} };
  return {
    initialProps,
    ...renderHook(({ rows, scope }) => useExpandedRows(rows, scope), {
      initialProps,
    }),
  };
}

const open = (result: { current: ReturnType<typeof useExpandedRows> }) => [
  ...result.current.expandedRows,
];

describe('useExpandedRows', () => {
  it('opens every expandable row at first', () => {
    const { result } = setup();
    expect(open(result)).toEqual([0, 2]);
    expect(result.current.allExpanded).toBe(true);
  });

  it('closes and opens one row', () => {
    const { result } = setup();
    act(() => result.current.toggleRow(0));
    expect(open(result)).toEqual([2]);
    expect(result.current.allExpanded).toBe(false);
    act(() => result.current.toggleRow(0));
    expect(result.current.allExpanded).toBe(true);
  });

  it('closes all rows, and opens all when one is closed', () => {
    const { result } = setup();
    act(() => result.current.toggleAll());
    expect(open(result)).toEqual([]);
    act(() => result.current.toggleRow(2));
    act(() => result.current.toggleAll());
    expect(open(result)).toEqual([0, 2]);
  });

  it('keeps closed rows on a rerender, and opens them for a new scope', () => {
    const { result, rerender, initialProps } = setup();
    act(() => result.current.toggleRow(0));
    rerender(initialProps);
    expect(open(result)).toEqual([2]);
    rerender({ ...initialProps, scope: {} });
    expect(open(result)).toEqual([0, 2]);
  });

  it('has nothing to expand without expandable rows', () => {
    const none: number[] = [];
    const { result } = renderHook(() => useExpandedRows(none, null));
    expect(result.current.canExpand).toBe(false);
    expect(result.current.allExpanded).toBe(false);
  });
});
