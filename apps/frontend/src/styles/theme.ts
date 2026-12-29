'use client';
import { createTheme, PaletteMode, type Theme } from '@mui/material/styles';
import { BACKGROUND_DEFAULT, BACKGROUND_PAPER } from './theme-background';
import React from 'react';
import type {} from '@mui/x-data-grid/themeAugmentation';

// Import design tokens from the server-safe constants file.
// Re-export so that existing imports from '@/styles/theme' continue to work.
import {
  GREYSCALE,
  BORDER_RADIUS,
  BACKDROP_COLORS,
  ELEVATION,
  FAB_GROUP_GAP,
  FAB_SIZE,
  GRID_CARD_INSET,
  GRID_TOOLBAR_MIN_HEIGHT,
  CONTROL_HEIGHT_SMALL,
  CONTROL_HEIGHT_VAR,
  rem,
} from './theme-constants';
import {
  contrastTextFor,
  RHESIS_PRIMARY_AA,
  deriveBrandAccents,
  deriveBrandPrimary,
  deriveBrandSecondary,
  deriveBrandSurfaces,
  deriveSecondaryAccents,
  type BrandAccents,
  type BrandSurfaces,
  type SecondaryAccents,
} from './brand-palette';
import {
  accessibleColors,
  fillUnderText,
  textOnFill,
  type PaletteColorLike,
} from './contrast';
export {
  GREYSCALE,
  BORDER_RADIUS,
  CONTROL_HEIGHT_SMALL,
  CONTROL_HEIGHT_VAR,
  BACKDROP_COLORS,
  ELEVATION,
  FAB_GROUP_GAP,
  FAB_SIZE,
  GRID_CARD_INSET,
  GRID_TOOLBAR_MIN_HEIGHT,
};

// Module-level, so every built theme shares the same function and themes
// built from the same options stay equal.
const focusRingRoot = ({ theme }: { theme: Theme }) => ({
  '&.Mui-focusVisible': {
    outline: `2px solid ${theme.palette.primary.main}`,
    outlineOffset: 2,
  },
});

// primary.main on the selected tint is about 3.7:1 in both modes; the darker
// (light mode) or lighter (dark mode) shade passes AA.
const selectedToggleRoot = ({ theme }: { theme: Theme }) => ({
  '&.Mui-selected': {
    color:
      theme.palette.mode === 'light'
        ? theme.palette.primary.dark
        : theme.palette.primary.light,
  },
});

/** Deployment brand overrides (`BRAND_PRIMARY_COLOR`, `BRAND_SECONDARY_COLOR`, `BRAND_FONT_FAMILY`). */
export interface BrandColors {
  primary?: string;
  secondary?: string;
  fontFamily?: string;
  /** Accessibility mode: raise every text and UI colour to WCAG AA contrast. */
  accessibilityMode?: boolean;
}

/** Surfaces text and controls sit on, which accessibility mode must clear. */
function contrastSurfaces(
  mode: PaletteMode,
  brandSurfaces: BrandSurfaces | undefined
): string[] {
  return mode === 'light'
    ? [
        '#FFFFFF',
        BACKGROUND_DEFAULT.light,
        GREYSCALE.light.surface1,
        GREYSCALE.light.surface2,
        GREYSCALE.light.fieldSurface,
        brandSurfaces?.light1 ?? '#F2F9FD',
        brandSurfaces?.light2 ?? '#E4F2FA',
      ]
    : [
        '#161B22',
        BACKGROUND_DEFAULT.dark,
        GREYSCALE.dark.surface1,
        GREYSCALE.dark.surface2,
        GREYSCALE.dark.fieldSurface,
        '#1F242B',
        '#2C2C2C',
      ];
}

/** Colors for Architect charts: a pale neutral for context, `series` in fixed order. */
export interface ArchitectChartPalette {
  /** Bars and areas that carry context, not the point. */
  neutral: string;
  /** The same role for lines, which need more contrast than a filled bar. */
  neutralLine: string;
  /** Series colors in assignment order; the first is also the focus accent. */
  series: string[];
}

/**
 * Define theme settings for both light and dark modes.
 *
 * `brand` overrides the Rhesis primary and secondary for white-label
 * deployments, threaded down from the root layout. Either colour can be set on
 * its own. When a colour is omitted every token below is the literal Figma
 * value, so the default Rhesis theme is unaffected by this parameter existing.
 */
const DEFAULT_FONT = 'Be Vietnam Pro';

const getDesignTokens = (mode: PaletteMode, brand: BrandColors = {}) => {
  const ff = brand.fontFamily
    ? `"${brand.fontFamily}", "${DEFAULT_FONT}", sans-serif`
    : `"${DEFAULT_FONT}", sans-serif`;
  // Brand fonts typically ship 300/400/700. Remap the intermediate weights
  // the theme uses (500, 600, 800) so they land on loaded weights instead of
  // triggering faux-bold synthesis. The default font has all weights, so no
  // remapping needed there.
  const w500 = brand.fontFamily ? 400 : 500;
  const w600 = brand.fontFamily ? 700 : 600;
  const w800 = brand.fontFamily ? 700 : 800;
  const brandColor = brand.primary;
  const brandPrimary = brandColor
    ? deriveBrandPrimary(brandColor, mode)
    : undefined;
  const brandSurfaces = brandColor
    ? deriveBrandSurfaces(brandColor)
    : undefined;
  const brandSecondary = brand.secondary
    ? deriveBrandSecondary(brand.secondary, mode)
    : undefined;
  // Accessibility mode: each helper is the identity when the mode is off, so
  // the default and branded themes are unchanged unless an org opts in.
  const a11y = brand.accessibilityMode
    ? accessibleColors(mode, contrastSurfaces(mode, brandSurfaces))
    : undefined;
  const ui = (color: string) => a11y?.ui(color) ?? color;
  const chipText = (color: string, background: string) =>
    a11y?.textOn(color, background) ?? color;
  const paletteColor = <T extends PaletteColorLike>(color: T): T =>
    a11y ? a11y.paletteColor(color) : color;
  const labelOn = (fill: string) =>
    a11y ? textOnFill(fill) : contrastTextFor(fill);

  // Read through a CSS variable so a screen can set its own height locally.
  const smallControlHeight = `var(${CONTROL_HEIGHT_VAR}, ${CONTROL_HEIGHT_SMALL}px)`;
  const baseGs = mode === 'light' ? GREYSCALE.light : GREYSCALE.dark;
  const gs = a11y
    ? {
        ...baseGs,
        label: a11y.text(baseGs.label),
        subtitle: a11y.text(baseGs.subtitle),
      }
    : baseGs;
  // Field and toggle outlines identify the control (1.4.11); dividers don't.
  const controlBorder = ui(gs.border);

  // Brand colours for the `components` overrides further down, which set
  // colours directly rather than reading `palette.primary`/`palette.secondary`.
  const baseAccent = deriveBrandAccents(mode, brandColor);
  const baseSecondaryAccent = deriveSecondaryAccents(mode, brand.secondary);
  const accent: BrandAccents = a11y
    ? (() => {
        const main = a11y.text(baseAccent.main);
        const contrastText = textOnFill(main);
        return {
          ...baseAccent,
          main,
          contrastText,
          mainHover: fillUnderText(baseAccent.mainHover, contrastText),
          onSurface: a11y.text(baseAccent.onSurface),
        };
      })()
    : baseAccent;
  const secondaryAccent: SecondaryAccents = a11y
    ? (() => {
        const main = a11y.text(baseSecondaryAccent.main);
        return {
          ...baseSecondaryAccent,
          main,
          onSurface: main,
          contrastText: textOnFill(main),
          hoverContrastText: textOnFill(baseSecondaryAccent.mainHover),
        };
      })()
    : baseSecondaryAccent;

  return {
    palette: {
      mode,
      ...(mode === 'light'
        ? {
            // Light mode - Rhesis AI colors
            primary: paletteColor(
              brandPrimary ?? {
                main: RHESIS_PRIMARY_AA, // Figma #0080AF, darkened to pass AA on white
                light: '#33A6CB', // lighter tint
                dark: '#005F82', // darker shade
                contrastText: '#FFFFFF',
              }
            ),
            secondary: paletteColor(
              brandSecondary ?? {
                main: '#FD6E12', // Secondary CTA Orange
                light: '#FDD803', // Accent Yellow
                dark: '#1A1A1A', // Dark Black
                contrastText: '#FFFFFF',
              }
            ),
            background: {
              default: BACKGROUND_DEFAULT.light,
              paper: BACKGROUND_PAPER.light,
              ...(brandSurfaces ?? {
                light1: '#F2F9FD',
                light2: '#E4F2FA',
                light3: '#C2E5F5',
                light4: '#33A6CB',
              }),
            },
            text: {
              primary: '#3D3D3D',
              secondary: '#1A1A1A',
              // MUI's default (#9e9e9e on white) is also used for real hints.
              ...(a11y && { disabled: a11y.text('#9E9E9E') }),
            },
            success: paletteColor({
              main: '#38ad87',
              contrastText: '#FFFFFF',
            }),
            warning: paletteColor({
              main: '#F57C00',
              contrastText: '#FFFFFF',
            }),
            error: paletteColor({
              // #de3355 was 4.46:1 on white; this is 5.15:1.
              main: '#d02848',
              contrastText: '#FFFFFF',
            }),
          }
        : {
            // Dark mode
            primary: paletteColor(
              brandPrimary ?? {
                main: '#33A6CB', // slightly lighter for dark bg readability
                light: '#66C2DC',
                dark: '#0080AF',
                // White on #33A6CB is 2.82:1; dark text is 6.72:1.
                contrastText: '#0D1117',
              }
            ),
            secondary: paletteColor(
              brandSecondary ?? {
                main: '#FD6E12',
                light: '#F78166',
                dark: '#58A6FF',
                contrastText: '#FFFFFF',
              }
            ),
            background: {
              default: BACKGROUND_DEFAULT.dark,
              paper: BACKGROUND_PAPER.dark,
              light1: '#0D1117',
              light2: '#161B22',
              light3: '#1F242B',
              light4: '#2C2C2C',
            },
            text: {
              primary: '#E6EDF3',
              secondary: '#A9B1BB',
              ...(a11y && { disabled: a11y.text('#8B8D91') }),
            },
            success: paletteColor({
              main: '#86EFAC',
              contrastText: '#000000',
            }),
            warning: paletteColor({
              main: '#FCD34D',
              contrastText: '#000000',
            }),
            error: paletteColor({
              main: '#FCA5A5',
              contrastText: '#000000',
            }),
          }),
      // The theme leaves `info` at MUI's default; accessible mode needs it set.
      ...(a11y && {
        info: a11y.paletteColor(
          mode === 'light'
            ? { main: '#0288D1', light: '#03A9F4', dark: '#01579B' }
            : { main: '#29B6F6', light: '#4FC3F7', dark: '#0288D1' }
        ),
      }),
      // Greyscale ramp available on palette for both modes
      greyscale: { ...gs, controlBorder },
      brandColor,
      brandSecondaryColor: brand.secondary,
      accessibilityMode: Boolean(brand.accessibilityMode),
    },
    shape: {
      borderRadius: 8,
      sharp: 0,
      circular: '50%',
    },
    typography: {
      fontFamily: ff,
      fontFamilyCode:
        '"SFMono-Regular", "Consolas", "Liberation Mono", "Menlo", monospace',
      h1: {
        fontFamily: ff,
        fontWeight: w800,
        fontSize: '3rem', // 48px
        lineHeight: rem(57.6),
        color: gs.title,
      },
      h2: {
        fontFamily: ff,
        fontWeight: w800,
        fontSize: '2.5rem', // 40px
        lineHeight: rem(48),
        color: gs.title,
      },
      h3: {
        fontFamily: ff,
        fontWeight: w800,
        fontSize: '2.0625rem', // 33px
        lineHeight: rem(39.6),
        color: gs.title,
      },
      h4: {
        fontFamily: ff,
        fontWeight: 700,
        fontSize: '1.75rem', // 28px – Figma H4/Bold
        lineHeight: rem(33.6),
        color: gs.title,
      },
      h5: {
        fontFamily: ff,
        fontWeight: 700,
        fontSize: '1.4375rem', // 23px
        lineHeight: rem(27.6),
        color: gs.title,
      },
      h6: {
        fontFamily: ff,
        fontWeight: w600,
        fontSize: '1.25rem', // 20px
        lineHeight: rem(24),
        color: gs.title,
      },
      body1: {
        fontFamily: ff,
        fontWeight: 400,
        fontSize: '1rem', // 16px
        lineHeight: rem(24),
        color: mode === 'light' ? '#3D3D3D' : '#E6EDF3',
      },
      body2: {
        fontFamily: ff,
        fontWeight: 400,
        fontSize: '0.875rem', // 14px
        lineHeight: rem(22),
        color: mode === 'light' ? '#3D3D3D' : '#E6EDF3',
      },
      button: {
        fontFamily: ff,
        fontWeight: w600,
        textTransform: 'none' as const,
        fontSize: '0.875rem', // 14px
      },
      caption: {
        fontFamily: ff,
        fontWeight: 400,
        fontSize: '0.75rem', // 12px
        lineHeight: rem(18),
        color: gs.subtitle,
      },
      subtitle1: {
        fontFamily: ff,
        fontWeight: w500,
        fontSize: '1rem',
        lineHeight: 1.75,
        color: mode === 'light' ? '#3D3D3D' : '#E6EDF3',
      },
      subtitle2: {
        fontFamily: ff,
        fontWeight: w500,
        fontSize: '0.875rem',
        lineHeight: 1.57,
        color: mode === 'light' ? '#3D3D3D' : '#E6EDF3',
      },
      overline: {
        fontFamily: ff,
        fontWeight: w600,
        fontSize: '0.75rem',
        lineHeight: rem(18),
        letterSpacing: '0.04em',
        textTransform: 'uppercase' as const,
        color: gs.subtitle,
      },
      // ── Figma-aligned custom variants ──────────────────────────────────
      bodyLReg: {
        fontFamily: ff,
        fontWeight: 400,
        fontSize: '1rem', // 16px
        lineHeight: rem(24),
        color: gs.body,
      },
      bodyMReg: {
        fontFamily: ff,
        fontWeight: 400,
        fontSize: '0.875rem', // 14px
        lineHeight: rem(22),
        color: gs.body,
      },
      bodyMBold: {
        fontFamily: ff,
        fontWeight: 700,
        fontSize: '0.875rem', // 14px
        lineHeight: rem(22),
        color: gs.body,
      },
      bodySReg: {
        fontFamily: ff,
        fontWeight: 400,
        fontSize: '0.75rem', // 12px
        lineHeight: rem(18),
        color: gs.body,
      },
      captionBold: {
        fontFamily: ff,
        fontWeight: w600,
        fontSize: '0.75rem', // 12px
        lineHeight: rem(18),
        color: gs.body,
      },
      // ── Legacy custom variants (kept for backwards-compat) ──────────────
      chartLabel: {
        fontFamily: ff,
        fontWeight: 400,
        fontSize: '0.75rem',
        lineHeight: 1.5,
        color: mode === 'light' ? '#3D3D3D' : '#FFFFFF',
      },
      chartTick: {
        fontFamily: ff,
        fontWeight: 400,
        fontSize: '0.625rem',
        lineHeight: 1.4,
        color: mode === 'light' ? '#3D3D3D' : '#FFFFFF',
      },
      helperText: {
        fontFamily: ff,
        fontWeight: 400,
        fontSize: '0.875rem',
        lineHeight: 1.43,
        color: mode === 'light' ? '#3D3D3D' : '#FFFFFF',
      },
      markdownH1Scale: '1.4em',
      markdownH2Scale: '1.25em',
      markdownH3Scale: '1.1em',
      markdownH4Scale: '1em',
    },
    components: {
      // Small heading styles (and the subtitles, which MUI maps to <h6>) are
      // used for card and section titles right under the page <h1>; as
      // <h4>-<h6> they skipped levels (WCAG 1.3.1). Pass an explicit
      // `component` for a deeper level.
      MuiTypography: {
        defaultProps: {
          variantMapping: {
            h4: 'h2',
            h5: 'h2',
            h6: 'h2',
            subtitle1: 'h2',
            subtitle2: 'h2',
          },
        },
      },
      // One visible keyboard focus ring for every button-like control (2.4.7).
      // MUI's defaults are a faint ripple or, on FABs, an offset shadow.
      MuiButtonBase: {
        styleOverrides: { root: focusRingRoot },
      },
      // These sit flush inside menus, lists and tab bars that clip anything
      // drawn outside them, so their ring goes inside the edge.
      MuiMenuItem: {
        styleOverrides: {
          root: { '&.Mui-focusVisible': { outlineOffset: -2 } },
        },
      },
      MuiListItemButton: {
        styleOverrides: {
          root: { '&.Mui-focusVisible': { outlineOffset: -2 } },
        },
      },
      MuiTab: {
        styleOverrides: {
          root: { '&.Mui-focusVisible': { outlineOffset: -2 } },
        },
      },
      // Spinners otherwise reach screen readers as an unnamed progressbar.
      MuiCircularProgress: {
        defaultProps: {
          'aria-label': 'Loading',
        },
      },
      MuiSvgIcon: {
        styleOverrides: {
          root: {
            fontWeight: 200,
          },
        },
      },
      MuiAppBar: {
        styleOverrides: {
          root: {
            backgroundColor: mode === 'light' ? accent.main : '#161B22',
            '& .MuiSvgIcon-root': {
              // Dark mode's bar is grey, so its icons stay white regardless.
              color: mode === 'light' ? accent.contrastText : '#FFFFFF',
            },
          },
        },
      },
      MuiDrawer: {
        styleOverrides: {
          root: {
            '& .MuiPaper-root': {
              backgroundColor: mode === 'light' ? '#FFFFFF' : '#161B22',
              color: gs.body,
              boxShadow: mode === 'light' ? ELEVATION.xs : 'none',
            },
            '& .MuiDivider-root': {
              margin: '16px 0',
              borderColor: mode === 'light' ? gs.border : '#2C2C2C',
            },
          },
        },
      },
      MuiDataGrid: {
        styleOverrides: {
          checkboxInput: {
            color: accent.onSurface,
            '&.Mui-checked, &.MuiCheckbox-indeterminate': {
              color: accent.onSurface,
            },
          },
        },
      },
      MuiPaper: {
        styleOverrides: {
          root: {
            backgroundColor: mode === 'light' ? '#FFFFFF' : '#161B22',
            // MUI lightens raised paper in dark mode with a white gradient, which
            // turned drawers grey against our own dark surfaces.
            backgroundImage: 'none',
          },
          elevation1: {
            boxShadow: ELEVATION.xs,
          },
          elevation2: {
            boxShadow: ELEVATION.s,
          },
          elevation6: {
            boxShadow: ELEVATION.m,
          },
          elevation8: {
            boxShadow: ELEVATION.l,
          },
        },
      },
      MuiButton: {
        styleOverrides: {
          root: {
            fontFamily: ff,
            fontWeight: w600,
            borderRadius: 8,
          },
        },
        variants: [
          {
            props: { variant: 'contained', color: 'primary' } as const,
            style: {
              backgroundColor: accent.main,
              color: accent.contrastText,
              '&:hover': { backgroundColor: accent.mainHover },
              '&.Mui-disabled': { backgroundColor: 'unset', color: 'unset' },
            },
          },
          {
            props: { variant: 'contained', color: 'secondary' } as const,
            style: {
              backgroundColor: secondaryAccent.main,
              color: secondaryAccent.contrastText,
              '&:hover': {
                backgroundColor: secondaryAccent.mainHover,
                color: secondaryAccent.hoverContrastText,
              },
            },
          },
          {
            props: { variant: 'outlined', color: 'primary' } as const,
            style: {
              color: accent.onSurface,
              borderColor: accent.onSurface,
              backgroundColor: 'transparent',
              '&:hover': {
                backgroundColor: accent.onSurface,
                color: labelOn(accent.onSurface),
                borderColor: accent.onSurface,
              },
            },
          },
          {
            props: { variant: 'outlined', color: 'secondary' } as const,
            style: {
              color: secondaryAccent.onSurface,
              borderColor: secondaryAccent.onSurface,
              backgroundColor: 'transparent',
              '&:hover': {
                backgroundColor: secondaryAccent.main,
                color: secondaryAccent.contrastText,
                borderColor: secondaryAccent.onSurface,
              },
            },
          },
          {
            props: { variant: 'text', color: 'primary' } as const,
            style: {
              color: accent.onSurface,
              '&:hover': {
                backgroundColor:
                  mode === 'light' ? accent.softHover : '#1F242B',
              },
            },
          },
          {
            // 'pill' is registered in ButtonPropsVariantOverrides below
            props: { variant: 'pill' as const },
            style: {
              borderRadius: 999,
              textTransform: 'none',
              fontWeight: w600,
              fontSize: '0.875rem',
              lineHeight: rem(22),
              paddingLeft: '16px',
              paddingRight: '16px',
              border: `1px solid ${controlBorder}`,
              color:
                mode === 'light' ? GREYSCALE.light.body : GREYSCALE.dark.body,
              backgroundColor: 'transparent',
              '&.active, &[aria-pressed="true"]': {
                backgroundColor: accent.main,
                color: accent.contrastText,
                borderColor: accent.main,
              },
              '&:hover': {
                backgroundColor:
                  mode === 'light'
                    ? GREYSCALE.light.surface1
                    : GREYSCALE.dark.surface1,
              },
            },
          },
        ],
      },
      MuiChip: {
        styleOverrides: {
          root: {
            fontFamily: ff,
            fontWeight: w500,
            // Tags and interactive chips stay rectangular; use GridBadge for pill badges.
            borderRadius: 4,
            fontSize: '0.75rem',
            paddingTop: '6px',
            paddingBottom: '6px',
            paddingLeft: '10px',
            paddingRight: '10px',
          },
          colorDefault: {
            backgroundColor:
              mode === 'light' ? GREYSCALE.light.surface2 : '#2C2C2C',
            color: mode === 'light' ? GREYSCALE.light.body : '#E6EDF3',
            '&.MuiChip-outlined': {
              borderColor: ui(
                mode === 'light' ? GREYSCALE.light.border : '#404040'
              ),
              backgroundColor: 'transparent',
            },
          },
          colorInfo: {
            backgroundColor: mode === 'light' ? '#E4F2FA' : '#1F2937',
            color: chipText(
              mode === 'light' ? '#1565C0' : '#93C5FD',
              mode === 'light' ? '#E4F2FA' : '#1F2937'
            ),
            '&.MuiChip-outlined': {
              borderColor: ui(mode === 'light' ? '#90CAF9' : '#3B82F6'),
              backgroundColor: 'transparent',
            },
          },
          colorSuccess: {
            backgroundColor: mode === 'light' ? '#E8F5E8' : '#1F2937',
            color: chipText(
              mode === 'light' ? '#2E7D32' : '#86EFAC',
              mode === 'light' ? '#E8F5E8' : '#1F2937'
            ),
            '&.MuiChip-outlined': {
              borderColor: ui(mode === 'light' ? '#2E7D32' : '#86EFAC'),
              backgroundColor: 'transparent',
            },
          },
          colorWarning: {
            backgroundColor: mode === 'light' ? '#FFF8E1' : '#1F2937',
            color: chipText(
              mode === 'light' ? '#F57C00' : '#FCD34D',
              mode === 'light' ? '#FFF8E1' : '#1F2937'
            ),
            '&.MuiChip-outlined': {
              borderColor: ui(mode === 'light' ? '#F57C00' : '#FCD34D'),
              backgroundColor: 'transparent',
            },
          },
          colorError: {
            backgroundColor: mode === 'light' ? '#FFEBEE' : '#1F2937',
            color: chipText(
              mode === 'light' ? '#C62828' : '#FCA5A5',
              mode === 'light' ? '#FFEBEE' : '#1F2937'
            ),
            '&.MuiChip-outlined': {
              borderColor: ui(mode === 'light' ? '#C62828' : '#FCA5A5'),
              backgroundColor: 'transparent',
            },
          },
        },
      },
      MuiTooltip: {
        styleOverrides: {
          tooltip: {
            fontFamily: ff,
            fontSize: '0.75rem', // 12px
            lineHeight: 1.4,
            padding: '6px 10px',
            backgroundColor: mode === 'light' ? '#FFFFFF' : '#1C2128',
            color: mode === 'light' ? '#1C2128' : '#E6EDF3',
            boxShadow: '0 2px 8px rgba(0,0,0,0.15)',
          },
          arrow: {
            color: mode === 'light' ? '#FFFFFF' : '#1C2128',
          },
        },
      },
      MuiCard: {
        styleOverrides: {
          root: {
            backgroundColor: mode === 'light' ? '#FFFFFF' : '#161B22',
            borderRadius: 12,
            boxShadow: ELEVATION.xs,
          },
        },
      },
      MuiTableCell: {
        styleOverrides: {
          root: {
            borderBottom: `1px solid ${mode === 'light' ? GREYSCALE.light.border : GREYSCALE.dark.border}`,
            fontFamily: ff,
            fontSize: '0.875rem', // 14px
            color:
              mode === 'light' ? GREYSCALE.light.body : GREYSCALE.dark.body,
            padding: '0 16px',
            height: '48px',
          },
          head: {
            backgroundColor:
              mode === 'light'
                ? GREYSCALE.light.surface1
                : GREYSCALE.dark.surface1,
            fontWeight: w600,
            color:
              mode === 'light' ? GREYSCALE.light.body : GREYSCALE.dark.body,
            height: '48px',
          },
        },
      },
      MuiTableRow: {
        styleOverrides: {
          root: {
            height: '48px',
            '&:hover': {
              backgroundColor:
                mode === 'light'
                  ? GREYSCALE.light.surface1
                  : GREYSCALE.dark.surface1,
            },
          },
        },
      },
      MuiTextField: {
        styleOverrides: {
          root: {
            '& .MuiOutlinedInput-root': {
              borderRadius: 8,
              '& fieldset': {
                borderColor: controlBorder,
              },
              '&:hover fieldset': {
                borderColor: accent.onSurface,
              },
            },
            ...(mode === 'dark' && {
              '& .MuiInputLabel-root': { color: gs.subtitle },
              '& .MuiFormHelperText-root': { color: gs.subtitle },
            }),
          },
        },
      },
      MuiOutlinedInput: {
        styleOverrides: {
          root: {
            borderRadius: 8,
            ...(mode === 'dark' && {
              color: gs.title,
              backgroundColor: gs.fieldSurface,
            }),
          },
          notchedOutline: {
            borderColor: controlBorder,
          },
          input: {
            ...(mode === 'dark' && { color: gs.title }),
          },
        },
      },
      MuiAutocomplete: {
        styleOverrides: {
          // MUI Autocomplete default uses padding:9px on inputRoot, making the
          // field ~44px tall. TextField/Select are ~56px. The InputLabel
          // transform (translate(14px,16.5px)) is calibrated for ~56px, so in
          // the shorter Autocomplete box the label sits below visual centre.
          // Setting minHeight to match ensures the label is properly centred.
          // Small ones take the shared control height instead, so they line up
          // with small selects, text fields and toggle buttons.
          inputRoot: {
            minHeight: '56px',
            '&.MuiInputBase-sizeSmall': {
              minHeight: smallControlHeight,
              paddingTop: 0,
              paddingBottom: 0,
            },
          },
        },
      },
      MuiInputBase: {
        styleOverrides: {
          sizeSmall: {
            '&:not(.MuiInputBase-multiline)': {
              minHeight: smallControlHeight,
            },
          },
        },
      },
      MuiToggleButton: {
        styleOverrides: {
          sizeSmall: { minHeight: smallControlHeight },
          root: selectedToggleRoot,
        },
      },
      MuiCssBaseline: {
        styleOverrides: {
          ':root': { [CONTROL_HEIGHT_VAR]: `${CONTROL_HEIGHT_SMALL}px` },
        },
      },
    },
    chartPalettes: {
      line: ['#0080AF', '#FD6E12', '#33A6CB', '#FDD803'],
      pie: ['#33A6CB', '#0080AF', '#005F82'],
      status: ['#2E7D32', '#F57C00', '#C62828'],
      categorical: [
        '#50B9E0',
        '#2AA1CE',
        '#FD6E12',
        '#FDD803',
        '#97D5EE',
        '#2E7D32',
        '#F57C00',
        '#C62828',
        '#1A1A1A',
        '#3D3D3D',
        '#58A6FF',
        '#F78166',
        '#86EFAC',
        '#FCD34D',
        '#FCA5A5',
        '#3BC4F2',
      ],
      // Architect charts use shades of the brand teal, kept apart from the solid brand
      // fill (bubbles, buttons) by lightness and lower chroma: pale teal for context, a
      // deeper muted teal for what the reply is about. Series step evenly in lightness
      // from that accent, so they read apart without color vision.
      architect:
        mode === 'light'
          ? {
              neutral: '#bdd6e0',
              neutralLine: '#80bbd3',
              series: ['#266077', '#317e9f', '#559dbb', '#80bbd3'],
            }
          : {
              neutral: '#2e4651',
              neutralLine: '#2a6581',
              series: ['#8ec0d4', '#5ba3c1', '#3884a5', '#2a6581'],
            },
    },
    elevation: {
      none: 0,
      subtle: 1,
      standard: 2,
      prominent: 6,
      modal: 8,
      xs: ELEVATION.xs,
    },
    customSpacing: {
      container: { small: 2, medium: 3, large: 4 },
      section: { small: 2, medium: 3, large: 4 },
    },
    iconSizes: {
      small: 16,
      medium: 24,
      large: 32,
      xlarge: 48,
    },
  };
};

const lightTheme = createTheme(getDesignTokens('light'));
const darkTheme = createTheme(getDesignTokens('dark'));

declare module '@mui/material/styles' {
  interface TypographyVariants {
    fontFamilyCode: string;
    // Figma-aligned variants
    bodyLReg: React.CSSProperties;
    bodyMReg: React.CSSProperties;
    bodyMBold: React.CSSProperties;
    bodySReg: React.CSSProperties;
    captionBold: React.CSSProperties;
    // Legacy variants
    chartLabel: React.CSSProperties;
    chartTick: React.CSSProperties;
    helperText: React.CSSProperties;
    markdownH1Scale: string;
    markdownH2Scale: string;
    markdownH3Scale: string;
    markdownH4Scale: string;
  }
  interface TypographyVariantsOptions {
    fontFamilyCode?: string;
    bodyLReg?: React.CSSProperties;
    bodyMReg?: React.CSSProperties;
    bodyMBold?: React.CSSProperties;
    bodySReg?: React.CSSProperties;
    captionBold?: React.CSSProperties;
    chartLabel?: React.CSSProperties;
    chartTick?: React.CSSProperties;
    helperText?: React.CSSProperties;
    markdownH1Scale?: string;
    markdownH2Scale?: string;
    markdownH3Scale?: string;
    markdownH4Scale?: string;
  }
  interface Theme {
    chartPalettes: {
      line: string[];
      pie: string[];
      status: string[];
      categorical: string[];
      architect: ArchitectChartPalette;
    };
    elevation: {
      none: number;
      subtle: number;
      standard: number;
      prominent: number;
      modal: number;
      xs: string;
    };
    shape: { borderRadius: number; sharp: number; circular: string };
    customSpacing: {
      container: { small: number; medium: number; large: number };
      section: { small: number; medium: number; large: number };
    };
    iconSizes: { small: number; medium: number; large: number; xlarge: number };
  }
  interface ThemeOptions {
    chartPalettes?: {
      line: string[];
      pie: string[];
      status: string[];
      categorical: string[];
      architect: ArchitectChartPalette;
    };
    elevation?: {
      none?: number;
      subtle?: number;
      standard?: number;
      prominent?: number;
      modal?: number;
      xs?: string;
    };
    customSpacing?: {
      container?: { small: number; medium: number; large: number };
      section?: { small: number; medium: number; large: number };
    };
    iconSizes?: {
      small: number;
      medium: number;
      large: number;
      xlarge: number;
    };
  }
  interface TypeBackground {
    light1?: string;
    light2?: string;
    light3?: string;
    light4?: string;
  }
  interface Palette {
    greyscale: {
      title: string;
      body: string;
      label: string;
      subtitle: string;
      border: string;
      /** Outline of an interactive control; meets 3:1 in accessibility mode (1.4.11). */
      controlBorder: string;
      surface1: string;
      surface2: string;
      fieldSurface: string;
      chipSurface: string;
    };
    /**
     * The raw configured `BRAND_PRIMARY_COLOR`, before any per-mode lightening.
     * Undefined on the default Rhesis theme.
     *
     * Carried on the palette so consumers that need the *unshifted* brand
     * colour — the auth pages, which run their own palette — can read it from
     * the ambient theme. That keeps server render and hydration in agreement;
     * reading `window.__ENV__` in those components instead would render Rhesis
     * blue on the server and swap after hydration.
     */
    brandColor?: string;
    /** The raw configured `BRAND_SECONDARY_COLOR`. Undefined on the default theme. */
    brandSecondaryColor?: string;
    /** Accessibility mode; read by the auth pages, which run their own palette. */
    accessibilityMode?: boolean;
  }
  interface PaletteOptions {
    greyscale?: {
      title?: string;
      body?: string;
      label?: string;
      subtitle?: string;
      border?: string;
      controlBorder?: string;
      surface1?: string;
      surface2?: string;
      fieldSurface?: string;
    };
    brandColor?: string;
    brandSecondaryColor?: string;
    accessibilityMode?: boolean;
  }
}

declare module '@mui/material/Typography' {
  interface TypographyPropsVariantOverrides {
    bodyLReg: true;
    bodyMReg: true;
    bodyMBold: true;
    bodySReg: true;
    captionBold: true;
    chartLabel: true;
    chartTick: true;
    helperText: true;
  }
}

declare module '@mui/material/Button' {
  interface ButtonPropsVariantOverrides {
    pill: true;
  }
}

export default lightTheme;
export { lightTheme, darkTheme, getDesignTokens };
