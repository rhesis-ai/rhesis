import { blend, getContrastRatio } from '@mui/system/colorManipulator';
import { createTheme } from '@mui/material/styles';
import { getDesignTokens } from '@/styles/theme';
import { UI_CONTRAST } from '@/styles/contrast';
import { stripBackground, verdictPalette } from '../summary-tokens';
import { alphaFor } from '../verdict-strip-render';
import type { RunClockFrame } from '../run-clock';
import type { CellState } from '../verdict-model';

const THEMES = (['light', 'dark'] as const).flatMap(mode =>
  [false, true].map(accessibilityMode => ({ mode, accessibilityMode }))
);

// Pending is an empty track and generating is dimmed on purpose.
const READABLE: CellState[] = [
  'passed',
  'failed',
  'error',
  'scored',
  'na',
  'evaluating',
];

const LONG_FINISHED: RunClockFrame = {
  clock: 99,
  t: 99,
  wall: 99,
  sinceComplete: 99,
  isTerminal: true,
};

describe.each(THEMES)(
  'verdictPalette in $mode mode, accessibility mode $accessibilityMode',
  ({ mode, accessibilityMode }) => {
    const theme = createTheme(getDesignTokens(mode, { accessibilityMode }));
    const palette = verdictPalette(theme);

    const contrast = (state: CellState, background: string) => {
      // As painted, so a passed cell is measured after its completion fade.
      const alpha = alphaFor(state, 0, palette, LONG_FINISHED, true);
      const painted = blend(background, palette[state].color, alpha);
      return getContrastRatio(painted, background);
    };

    it.each(READABLE)('keeps %s cells at 3:1 on the card', state => {
      expect(
        contrast(state, theme.palette.background.paper)
      ).toBeGreaterThanOrEqual(UI_CONTRAST);
      expect(contrast(state, stripBackground(theme))).toBeGreaterThanOrEqual(
        UI_CONTRAST
      );
    });

    it('keeps failures more prominent than passes', () => {
      const { paper } = theme.palette.background;
      expect(contrast('failed', paper)).toBeGreaterThan(
        contrast('passed', paper)
      );
    });
  }
);
