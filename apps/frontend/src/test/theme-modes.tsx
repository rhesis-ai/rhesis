import React from 'react';
import { ThemeProvider, type Theme } from '@mui/material/styles';
import { darkTheme, lightTheme } from '@/styles/theme';

/** Both colour modes, for running each axe check in light and dark. */
export const THEME_MODES: ReadonlyArray<readonly [string, Theme]> = [
  ['light', lightTheme],
  ['dark', darkTheme],
];

/** A `render` wrapper that puts the tree in `theme`. */
export function themeWrapper(theme: Theme) {
  return function ThemeWrapper({ children }: { children: React.ReactNode }) {
    return <ThemeProvider theme={theme}>{children}</ThemeProvider>;
  };
}
