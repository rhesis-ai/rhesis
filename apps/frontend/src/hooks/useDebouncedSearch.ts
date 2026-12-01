'use client';

import { useEffect, useState } from 'react';

/** Wait this long after the last keystroke before searching. */
export const SEARCH_DEBOUNCE_MS = 300;

/** Shorter terms match nearly everything and are the slowest to search, so they search nothing. */
export const MIN_SEARCH_LENGTH = 2;

/**
 * The search term to send: *value*, trimmed, once typing pauses, and empty
 * while it is shorter than MIN_SEARCH_LENGTH. Clearing the box applies at once.
 */
export function useDebouncedSearch(value: string): string {
  const trimmed = value.trim();
  const term = trimmed.length >= MIN_SEARCH_LENGTH ? trimmed : '';
  const [debounced, setDebounced] = useState(term);
  useEffect(() => {
    if (!term) {
      setDebounced('');
      return;
    }
    const timer = window.setTimeout(
      () => setDebounced(term),
      SEARCH_DEBOUNCE_MS
    );
    return () => window.clearTimeout(timer);
  }, [term]);
  return debounced;
}
