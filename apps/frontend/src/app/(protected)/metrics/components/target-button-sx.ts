import type { Theme } from '@mui/material/styles';
import { CONTROL_HEIGHT_VAR } from '@/styles/theme-constants';

/** The control height alone, for a shared button style placed among these controls. */
export const TARGET_HEIGHT_SX = {
  minHeight: `var(${CONTROL_HEIGHT_VAR})`,
} as const;

/**
 * Buttons in the Target and Judge sections, styled as the segmented controls
 * and fields beside them: the theme's control height, the shape's radius and
 * the segments' type. Local to these sections, so other screens keep MUI's
 * button sizes.
 */
export const TARGET_BUTTON_SX = {
  ...TARGET_HEIGHT_SX,
  px: 1.75,
  borderRadius: 1,
  // The size of body2 only: its colour would override the button's.
  fontSize: (theme: Theme) => theme.typography.body2.fontSize,
  lineHeight: (theme: Theme) => theme.typography.body2.lineHeight,
  fontWeight: 'medium',
  textTransform: 'none',
  whiteSpace: 'nowrap',
} as const;

/**
 * The primary for text on the grey of the summary box and the describe band:
 * the darker primary in light mode, the lighter one in dark, as a selected
 * segment's label. The plain primary falls under AA there once a hover tints it.
 */
export const PRIMARY_ON_GREY = (theme: Theme) =>
  theme.palette.mode === 'light'
    ? theme.palette.primary.dark
    : theme.palette.primary.light;
