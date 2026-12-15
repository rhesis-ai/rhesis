import type { KeyboardEvent } from 'react';
import { isImeComposing } from '../keyboard';

const keydown = (isComposing: boolean, keyCode: number) =>
  ({ nativeEvent: { isComposing, keyCode } }) as KeyboardEvent;

describe('isImeComposing', () => {
  it('is true while composing and for keyCode 229, false otherwise', () => {
    expect(isImeComposing(keydown(true, 13))).toBe(true);
    expect(isImeComposing(keydown(false, 229))).toBe(true);
    expect(isImeComposing(keydown(false, 13))).toBe(false);
  });
});
