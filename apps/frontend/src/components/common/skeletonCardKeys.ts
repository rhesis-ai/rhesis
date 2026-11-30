/** Cards a loading view draws: two rows at the directories' three columns. */
const SKELETON_CARD_COUNT = 6;

/**
 * Keys for a loading view's placeholder cards.
 *
 * A plain module on purpose: this lived in the 'use client' EntityCard, and
 * importing a non-component value across client modules came back undefined
 * after hot reloads, breaking the requirements loading view on the server.
 */
export const skeletonCardKeys = Array.from(
  { length: SKELETON_CARD_COUNT },
  (_, i) => `skeleton-card-${i}`
);
