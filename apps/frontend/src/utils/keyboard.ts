import type { KeyboardEvent } from 'react';

/**
 * True while a keydown belongs to an IME composition. Safari fires the Enter
 * that confirms a candidate after composition has ended, so `isComposing` is
 * false there and only the legacy keyCode 229 identifies it.
 */
export function isImeComposing(event: KeyboardEvent): boolean {
  return event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229;
}
