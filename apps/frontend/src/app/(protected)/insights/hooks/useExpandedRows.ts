import { useCallback, useEffect, useState } from 'react';

/**
 * Which rows of insights cards are open. All of them are at first, and again
 * whenever `scope` or the rows change, because the indices then mean other cards.
 */
export function useExpandedRows(expandableRows: number[], scope: unknown) {
  const [expandedRows, setExpandedRows] = useState<Set<number>>(new Set());

  useEffect(() => {
    setExpandedRows(new Set(expandableRows));
  }, [expandableRows, scope]);

  const allExpanded =
    expandableRows.length > 0 &&
    expandableRows.every(index => expandedRows.has(index));

  const toggleAll = useCallback(() => {
    setExpandedRows(allExpanded ? new Set() : new Set(expandableRows));
  }, [allExpanded, expandableRows]);

  const toggleRow = useCallback((rowIndex: number) => {
    setExpandedRows(prev => {
      const next = new Set(prev);
      if (next.has(rowIndex)) next.delete(rowIndex);
      else next.add(rowIndex);
      return next;
    });
  }, []);

  return {
    expandedRows,
    canExpand: expandableRows.length > 0,
    allExpanded,
    toggleAll,
    toggleRow,
  };
}
