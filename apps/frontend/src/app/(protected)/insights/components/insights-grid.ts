/**
 * The column track shared by the insights card grids, so by span and by
 * requirement stay side by side at the same widths rather than drifting apart.
 */
export const INSIGHTS_GRID_COLUMNS = {
  xs: '1fr',
  md: '1fr 1fr 1fr',
} as const;

const INSIGHTS_CARDS_PER_ROW = 3;

/** The cards as rows, each of which opens and closes as one. */
export function chunkIntoRows<T>(cards: T[]): T[][] {
  const rows: T[][] = [];
  for (let i = 0; i < cards.length; i += INSIGHTS_CARDS_PER_ROW) {
    rows.push(cards.slice(i, i + INSIGHTS_CARDS_PER_ROW));
  }
  return rows;
}
