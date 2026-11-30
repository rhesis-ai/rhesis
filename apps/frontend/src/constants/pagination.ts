/**
 * Pagination appears only above this many items, on grids and card views alike:
 * at ten or fewer, "1–4 of 4" with dead arrows is noise.
 */
export const PAGINATION_HIDDEN_UP_TO = 10;

/**
 * Whether to show pagination. Past the first page it always shows, so a filter
 * that shrinks the list never strands someone on an empty page with no way back.
 */
export function showsPagination(totalCount: number, page = 0): boolean {
  return totalCount > PAGINATION_HIDDEN_UP_TO || page > 0;
}
