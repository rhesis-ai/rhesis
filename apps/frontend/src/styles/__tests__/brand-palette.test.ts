import {
  darken,
  decomposeColor,
  getContrastRatio,
  getLuminance,
  lighten,
} from '@mui/system/colorManipulator';
import {
  contrastTextFor,
  deriveBrandAccents,
  deriveBrandPrimary,
  deriveBrandSecondary,
  deriveBrandSurfaces,
  deriveSecondaryAccents,
  ensureContrast,
} from '../brand-palette';
import { getDesignTokens } from '../theme';

/** A dark brand colour, far enough from Rhesis blue to make swaps obvious. */
const BRAND = '#6A1B9A';
/** A pale brand colour, to prove contrast is computed and not assumed white. */
const PALE_BRAND = '#FDD803';
/** A navy that disappears on dark surfaces — the case that started this. */
const NAVY = '#0B1E4D';

describe('contrastTextFor', () => {
  it('uses white on a dark brand colour', () => {
    expect(contrastTextFor(BRAND)).toBe('#FFFFFF');
  });

  it('uses near-black on a pale brand colour', () => {
    expect(contrastTextFor(PALE_BRAND)).toBe('#1A1A1A');
  });

  it('always clears the WCAG UI-component ratio', () => {
    for (const color of [BRAND, PALE_BRAND, '#808080', '#FFFFFF', '#000000']) {
      expect(
        getContrastRatio(color, contrastTextFor(color))
      ).toBeGreaterThanOrEqual(3);
    }
  });
});

describe('deriveBrandPrimary', () => {
  it('keeps the brand colour as light-mode main', () => {
    expect(deriveBrandPrimary(BRAND, 'light').main).toBe(BRAND);
  });

  it('lifts main further than the dark shade in dark mode', () => {
    const dark = deriveBrandPrimary(BRAND, 'dark');
    expect(getLuminance(dark.dark)).toBeLessThan(getLuminance(dark.main));
    // A colour that reads on dark paper as it is stays exact.
    expect(deriveBrandPrimary('#C62828', 'dark').dark).toBe('#C62828');
    expect(dark.main).not.toBe(BRAND);
    // Lighter against a dark surface, matching how the Rhesis dark palette
    // promotes #33A6CB over #0080AF.
    expect(getContrastRatio(dark.main, '#0D1117')).toBeGreaterThan(
      getContrastRatio(BRAND, '#0D1117')
    );
  });

  it('reproduces the hand-picked Rhesis shades from #0080AF', () => {
    // The factors in brand-palette.ts were fitted to the Figma palette; if
    // someone retunes them, this is the check that says how far they drifted.
    const light = deriveBrandPrimary('#0080AF', 'light');
    // Designed #005F82 is rgb(0, 95, 130) — one unit per channel away.
    expect(light.dark).toBe('rgb(0, 94, 129)');
  });

  it('picks readable button text whatever main ends up as', () => {
    for (const brand of [BRAND, PALE_BRAND, NAVY]) {
      for (const mode of ['light', 'dark'] as const) {
        const p = deriveBrandPrimary(brand, mode);
        expect(getContrastRatio(p.main, p.contrastText)).toBeGreaterThanOrEqual(
          3
        );
      }
    }
  });

  it('darkens a pale brand colour until it shows on white', () => {
    const main = deriveBrandPrimary(PALE_BRAND, 'light').main;
    expect(getContrastRatio(main, '#FFFFFF')).toBeGreaterThanOrEqual(3);
  });

  it('lifts a dark brand colour until it shows on dark paper', () => {
    const main = deriveBrandPrimary(NAVY, 'dark').main;
    expect(getContrastRatio(main, '#161B22')).toBeGreaterThanOrEqual(4.5);
  });
});

describe('ensureContrast', () => {
  it('returns a passing colour untouched', () => {
    expect(ensureContrast('#0080AF', '#FFFFFF', 3)).toBe('#0080AF');
  });

  it('lifts on a dark background and darkens on a light one', () => {
    const lifted = ensureContrast(NAVY, '#030712', 4.5);
    expect(getContrastRatio(lifted, '#030712')).toBeGreaterThanOrEqual(4.5);
    const darkened = ensureContrast(PALE_BRAND, '#FFFFFF', 3);
    expect(getContrastRatio(darkened, '#FFFFFF')).toBeGreaterThanOrEqual(3);
    expect(getLuminance(darkened)).toBeLessThan(getLuminance(PALE_BRAND));
  });

  it('stops near the target instead of jumping to white', () => {
    const lifted = ensureContrast(NAVY, '#030712', 4.5);
    expect(getContrastRatio(lifted, '#030712')).toBeLessThan(5);
  });

  it('keeps the hue, so a lifted navy stays blue rather than slate', () => {
    // Mixing with white (MUI's lighten) greys it toward slate; moving HSL
    // lightness keeps blue clearly dominant.
    const [r, g, b] = decomposeColor(
      ensureContrast(NAVY, '#030712', 4.5)
    ).values;
    expect(b - r).toBeGreaterThan(120);
    expect(b).toBeGreaterThan(g);
  });
});

describe('deriveBrandSurfaces', () => {
  it('lands near the designed Rhesis tints for #0080AF', () => {
    const surfaces = deriveBrandSurfaces('#0080AF');
    // Designed #F2F9FD is rgb(242, 249, 253) and #E4F2FA is rgb(228, 242, 250);
    // the derived tints sit within a few units of both.
    expect(surfaces.light1).toBe('rgb(242, 248, 251)');
    expect(surfaces.light2).toBe('rgb(229, 242, 247)');
  });

  it('orders the tints from lightest to strongest', () => {
    const s = deriveBrandSurfaces(BRAND);
    const contrastOnWhite = (c: string) => getContrastRatio(c, '#FFFFFF');
    expect(contrastOnWhite(s.light1)).toBeLessThan(contrastOnWhite(s.light2));
    expect(contrastOnWhite(s.light2)).toBeLessThan(contrastOnWhite(s.light3));
    expect(contrastOnWhite(s.light3)).toBeLessThan(contrastOnWhite(s.light4));
  });
});

describe('deriveBrandAccents', () => {
  it('returns the AA Rhesis primary when no brand colour is set', () => {
    // #0080AF darkened just enough to pass AA as text on white.
    expect(deriveBrandAccents('light')).toEqual({
      main: '#0077A3',
      mainHover: '#005F82',
      contrastText: '#FFFFFF',
      onSurface: '#0077A3',
      softHover: 'rgba(0, 119, 163, 0.04)',
    });
    expect(deriveBrandAccents('dark').onSurface).toBe('#33A6CB');
  });

  it('uses the brand colour for solid fills when it stands out', () => {
    expect(deriveBrandAccents('light', BRAND).main).toBe(BRAND);
    expect(deriveBrandAccents('dark', '#C62828').main).toBe('#C62828');
  });

  it('keeps the hover fill visible on dark paper', () => {
    const { mainHover } = deriveBrandAccents('dark', NAVY);
    expect(getContrastRatio(mainHover, '#161B22')).toBeGreaterThanOrEqual(3);
  });

  it('lifts a solid fill that would vanish into dark paper', () => {
    const { main, contrastText } = deriveBrandAccents('dark', NAVY);
    expect(getContrastRatio(main, '#161B22')).toBeGreaterThanOrEqual(3);
    expect(getContrastRatio(main, contrastText)).toBeGreaterThanOrEqual(3);
  });

  it('lightens only the on-surface colour for dark mode', () => {
    expect(deriveBrandAccents('dark', BRAND).onSurface).not.toBe(BRAND);
    expect(deriveBrandAccents('light', BRAND).onSurface).toBe(BRAND);
  });
});

describe('deriveBrandSecondary', () => {
  it('builds a lighten/darken ramp around the configured colour', () => {
    const s = deriveBrandSecondary(BRAND, 'light');
    expect(s.main).toBe(BRAND);
    expect(s.light).not.toBe(s.main);
    expect(s.dark).not.toBe(s.main);
    expect(getContrastRatio(s.light, '#FFFFFF')).toBeLessThan(
      getContrastRatio(s.dark, '#FFFFFF')
    );
  });

  it('picks readable label text for a pale secondary', () => {
    expect(deriveBrandSecondary(PALE_BRAND, 'dark').contrastText).toBe(
      '#1A1A1A'
    );
    expect(deriveBrandSecondary(BRAND, 'light').contrastText).toBe('#FFFFFF');
  });
});

describe('deriveSecondaryAccents', () => {
  it('returns the Figma literals verbatim when nothing is configured', () => {
    // Including the orange→yellow hover and its dark label, so the default
    // secondary button is untouched.
    expect(deriveSecondaryAccents('light')).toEqual({
      main: '#FD6E12',
      onSurface: '#FD6E12',
      mainHover: '#FDD803',
      contrastText: '#FFFFFF',
      hoverContrastText: '#1A1A1A',
    });
  });

  it('brightens on hover, matching the Rhesis behaviour', () => {
    const a = deriveSecondaryAccents('light', BRAND);
    expect(getContrastRatio(a.mainHover, '#FFFFFF')).toBeLessThan(
      getContrastRatio(a.main, '#FFFFFF')
    );
  });

  it('recomputes the label colour for the lighter hover fill', () => {
    // A hover fill light enough to need dark text must not keep white text.
    const a = deriveSecondaryAccents('light', PALE_BRAND);
    expect(a.hoverContrastText).toBe('#1A1A1A');
  });

  it('keeps the exact fill and moves only the outlined colour', () => {
    const a = deriveSecondaryAccents('light', PALE_BRAND);
    expect(a.main).toBe(PALE_BRAND);
    expect(getContrastRatio(a.onSurface, '#FFFFFF')).toBeGreaterThanOrEqual(3);
  });
});

describe('any brand colour', () => {
  // Every combination of six levels per channel, so black, white, very dark and
  // very pale colours of every hue are all in there.
  const LEVELS = ['00', '33', '66', '99', 'CC', 'FF'];
  const COLORS = LEVELS.flatMap(r =>
    LEVELS.flatMap(g => LEVELS.map(b => `#${r}${g}${b}`))
  );
  const PAPER = { light: '#FFFFFF', dark: '#161B22' };

  it.each(['light', 'dark'] as const)(
    'gives shades that read on the page and under their label in %s mode',
    mode => {
      const failures = COLORS.flatMap(color => {
        const { palette, components } = getDesignTokens(mode, {
          primary: color,
          secondary: color,
        });
        const { primary, secondary } = palette;
        const outlined = components.MuiButton.variants.find(
          ({ props }) =>
            'color' in props &&
            props.variant === 'outlined' &&
            props.color === 'secondary'
        )?.style as { color: string; borderColor: string };
        const pairs: Record<string, [string, string]> = {
          'primary.main on page': [primary.main, PAPER[mode]],
          'primary.light on page': [primary.light, PAPER[mode]],
          'primary.dark on page': [primary.dark, PAPER[mode]],
          'label on primary.main': [primary.contrastText, primary.main],
          'label on primary.dark': [primary.contrastText, primary.dark],
          'secondary.main on page': [secondary.main, PAPER[mode]],
          'secondary.light on page': [secondary.light, PAPER[mode]],
          'secondary.dark on page': [secondary.dark, PAPER[mode]],
          'label on secondary.main': [secondary.contrastText, secondary.main],
          'label on secondary.dark': [secondary.contrastText, secondary.dark],
          'outlined secondary label': [outlined.color, PAPER[mode]],
          'outlined secondary border': [outlined.borderColor, PAPER[mode]],
        };
        return Object.entries(pairs)
          .filter(([, [a, b]]) => getContrastRatio(a, b) < 3)
          .map(([name]) => `${color}: ${name}`);
      });
      expect(failures).toEqual([]);
    }
  );

  it('leaves shades that already read as they were', () => {
    expect(deriveBrandPrimary(BRAND, 'light')).toEqual({
      main: BRAND,
      light: lighten(BRAND, 0.25),
      dark: darken(BRAND, 0.26),
      contrastText: '#FFFFFF',
    });
    expect(deriveBrandSecondary(BRAND, 'light')).toEqual(
      deriveBrandPrimary(BRAND, 'light')
    );
  });

  it('still darkens on hover when a pale colour had to be darkened', () => {
    const { main, dark } = deriveBrandPrimary(PALE_BRAND, 'light');
    expect(getLuminance(dark)).toBeLessThan(getLuminance(main));
  });

  it('still lightens on hover when a dark colour had to be lifted', () => {
    for (const shades of [
      deriveBrandPrimary(NAVY, 'dark'),
      deriveBrandSecondary(NAVY, 'dark'),
    ]) {
      expect(getLuminance(shades.light)).toBeGreaterThan(
        getLuminance(shades.main)
      );
    }
  });
});

describe('getDesignTokens brand integration', () => {
  it('is byte-identical to the Rhesis palette when no brand colour is passed', () => {
    // The regression guard: adding the parameter must not shift the default look.
    for (const mode of ['light', 'dark'] as const) {
      const palette = getDesignTokens(mode).palette;
      expect(palette.primary).toEqual(
        mode === 'light'
          ? {
              main: '#0077A3',
              light: '#33A6CB',
              dark: '#005F82',
              contrastText: '#FFFFFF',
            }
          : {
              main: '#33A6CB',
              light: '#66C2DC',
              dark: '#0080AF',
              contrastText: '#0D1117',
            }
      );
      expect(palette.secondary).toEqual(
        mode === 'light'
          ? {
              main: '#FD6E12',
              light: '#FDD803',
              dark: '#1A1A1A',
              contrastText: '#FFFFFF',
            }
          : {
              main: '#FD6E12',
              light: '#F78166',
              dark: '#58A6FF',
              contrastText: '#FFFFFF',
            }
      );
      expect(palette.brandColor).toBeUndefined();
      expect(palette.brandSecondaryColor).toBeUndefined();
    }

    expect(getDesignTokens('light').palette.background).toMatchObject({
      light1: '#F2F9FD',
      light2: '#E4F2FA',
      light3: '#C2E5F5',
      light4: '#33A6CB',
    });
  });

  it('applies a brand colour to the palette and exposes the raw value', () => {
    const palette = getDesignTokens('light', { primary: BRAND }).palette;
    expect(palette.primary.main).toBe(BRAND);
    expect(palette.brandColor).toBe(BRAND);
    expect(palette.background.light4).not.toBe('#33A6CB');
  });

  it('lets either colour be set on its own', () => {
    // A deployment that only wants a new primary must not lose the Rhesis
    // secondary, and vice versa.
    const primaryOnly = getDesignTokens('light', { primary: BRAND }).palette;
    expect(primaryOnly.primary.main).toBe(BRAND);
    expect(primaryOnly.secondary.main).toBe('#FD6E12');

    const secondaryOnly = getDesignTokens('light', {
      secondary: BRAND,
    }).palette;
    expect(secondaryOnly.secondary.main).toBe(BRAND);
    expect(secondaryOnly.primary.main).toBe('#0077A3');
    expect(secondaryOnly.background.light1).toBe('#F2F9FD');
  });

  it('leaves dark-mode background tints as greys', () => {
    // Only light mode's light1-4 are brand-tinted; dark's are true greys.
    expect(
      getDesignTokens('dark', { primary: BRAND }).palette.background
    ).toMatchObject({
      light1: '#0D1117',
      light2: '#161B22',
    });
  });
});
