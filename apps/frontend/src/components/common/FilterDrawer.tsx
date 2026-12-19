'use client';

import * as React from 'react';
import { rem } from '@/styles/theme-constants';

// ── useFilterDrawerDraft ───────────────────────────────────────────────────────

/**
 * Manages the "draft" filter state that lives inside a filter drawer.
 *
 * Behaviour:
 * - Draft is reset to `committed` whenever the drawer opens.
 * - `handleReset` resets draft to `empty` (matches the "Reset" button).
 * - `handleApply` commits the draft via `onApply` then closes the drawer.
 */
const SHORT_VIEWPORT = '@media (max-height: 600px)';

export function useFilterDrawerDraft<T>(
  open: boolean,
  committed: T,
  empty: T,
  onApply: (filters: T) => void,
  onClose: () => void
): {
  draft: T;
  setDraft: React.Dispatch<React.SetStateAction<T>>;
  handleReset: () => void;
  handleApply: () => void;
} {
  const [draft, setDraft] = React.useState<T>(committed);

  React.useEffect(() => {
    if (open) setDraft(committed);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const handleReset = React.useCallback(() => setDraft(empty), [empty]);

  const handleApply = React.useCallback(() => {
    onApply(draft);
    onClose();
  }, [draft, onApply, onClose]);

  return { draft, setDraft, handleReset, handleApply };
}
import {
  Box,
  Button,
  ButtonBase,
  Collapse,
  Drawer,
  IconButton,
  Typography,
} from '@mui/material';
import type { SxProps, Theme } from '@mui/material/styles';
import CloseIcon from '@mui/icons-material/Close';
import KeyboardArrowUpIcon from '@mui/icons-material/KeyboardArrowUp';
import KeyboardArrowDownIcon from '@mui/icons-material/KeyboardArrowDown';
import { BACKDROP_COLORS, BORDER_RADIUS } from '@/styles/theme';

// ── FilterDrawerShell ──────────────────────────────────────────────────────────

interface FilterDrawerShellProps {
  open: boolean;
  onClose: () => void;
  /** Omit to hide the Reset button. */
  onReset?: () => void;
  /** Label for the reset button. Defaults to "Reset". */
  resetLabel?: string;
  /** Omit to hide the Apply button (e.g. when selection has immediate effect). */
  onApply?: () => void;
  title?: string;
  children: React.ReactNode;
  /** Defaults to 'left'. */
  anchor?: 'left' | 'right';
}

/**
 * Shell for filter side-drawers.
 * Provides a consistent header ("Filter" + close icon),
 * a scrollable content area, and a sticky footer with Reset/Apply buttons.
 * Pass `onApply` to show the Apply button; omit it when selection has immediate effect.
 */
export function FilterDrawerShell({
  open,
  onClose,
  onReset,
  resetLabel = 'Reset',
  onApply,
  title = 'Filter',
  children,
  anchor = 'left',
}: FilterDrawerShellProps) {
  const titleId = React.useId();
  return (
    <Drawer
      anchor={anchor}
      open={open}
      onClose={onClose}
      variant="temporary"
      ModalProps={{ keepMounted: true }}
      PaperProps={{
        // The drawer is a dialog, so its title names it.
        'aria-labelledby': titleId,
        sx: {
          // Full width on narrow viewports (WCAG 1.4.10).
          width: { xs: '100%', sm: 430 },
          maxWidth: '100%',
          display: 'flex',
          flexDirection: 'column',
          p: 3.75,
          gap: 3.75,
          boxSizing: 'border-box',
          // Short screens (high zoom): scroll the whole drawer, or header and
          // buttons leave only a sliver for the filters.
          [SHORT_VIEWPORT]: { overflowY: 'auto', p: 2, gap: 2 },
        },
      }}
      sx={{
        '& .MuiBackdrop-root': {
          backgroundColor: BACKDROP_COLORS.filter,
        },
      }}
    >
      {/* Header */}
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexShrink: 0,
        }}
      >
        <Typography
          id={titleId}
          sx={{
            fontSize: rem(22),
            fontWeight: 700,
            color: theme => theme.palette.greyscale.title,
            lineHeight: 1.1,
          }}
        >
          {title}
        </Typography>
        <IconButton
          size="small"
          onClick={onClose}
          aria-label="close"
          sx={{ color: theme => theme.palette.greyscale.label }}
        >
          <CloseIcon fontSize="small" />
        </IconButton>
      </Box>

      {/* Content */}
      <Box
        sx={{
          flex: 1,
          overflowY: 'auto',
          display: 'flex',
          flexDirection: 'column',
          gap: 5,
          pt: '4px',
          [SHORT_VIEWPORT]: { flex: '0 0 auto', overflowY: 'visible', gap: 3 },
        }}
      >
        {children}
      </Box>

      {/* Footer — hidden when neither button is needed */}
      {(onReset || onApply) && (
        <Box
          sx={{
            display: 'flex',
            justifyContent: 'flex-end',
            gap: '20px',
            flexShrink: 0,
          }}
        >
          {onReset && (
            <Button
              variant="outlined"
              onClick={onReset}
              sx={{
                borderWidth: 2,
                borderColor: 'primary.main',
                color: 'primary.main',
                fontWeight: 700,
                fontSize: rem(14),
                borderRadius: BORDER_RADIUS.sm,
                px: '16px',
                py: '8px',
                '&:hover': { borderWidth: 2 },
              }}
            >
              {resetLabel}
            </Button>
          )}
          {onApply && (
            <Button
              variant="contained"
              onClick={onApply}
              sx={{
                fontWeight: 700,
                fontSize: rem(14),
                borderRadius: BORDER_RADIUS.sm,
                px: '16px',
                py: '8px',
              }}
            >
              Apply
            </Button>
          )}
        </Box>
      )}
    </Drawer>
  );
}

// ── FilterSection ──────────────────────────────────────────────────────────────

interface FilterSectionProps {
  title: string;
  children: React.ReactNode;
  defaultOpen?: boolean;
}

/**
 * Labeled collapsible section within a FilterDrawerShell.
 */
export function FilterSection({
  title,
  children,
  defaultOpen = true,
}: FilterSectionProps) {
  const [open, setOpen] = React.useState(defaultOpen);
  return (
    <Box
      sx={{
        borderTop: theme => `1px solid ${theme.palette.greyscale.border}`,
        pt: '20px',
        display: 'flex',
        flexDirection: 'column',
        gap: '20px',
      }}
    >
      <ButtonBase
        onClick={() => setOpen(o => !o)}
        sx={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          width: '100%',
          userSelect: 'none',
        }}
      >
        <Typography
          sx={{
            fontSize: rem(18),
            fontWeight: 700,
            color: theme => theme.palette.greyscale.title,
            lineHeight: rem(25),
          }}
        >
          {title}
        </Typography>
        {open ? (
          <KeyboardArrowUpIcon
            sx={{
              fontSize: rem(20),
              color: theme => theme.palette.greyscale.label,
            }}
          />
        ) : (
          <KeyboardArrowDownIcon
            sx={{
              fontSize: rem(20),
              color: theme => theme.palette.greyscale.label,
            }}
          />
        )}
      </ButtonBase>
      <Collapse in={open}>
        <Box sx={{ pb: '4px' }}>{children}</Box>
      </Collapse>
    </Box>
  );
}

// ── filterChipSx ──────────────────────────────────────────────────────────────

/**
 * Returns MUI `sx` styles for a toggle-chip button inside a filter drawer.
 * Pass `true` when the option is currently selected.
 */
export function filterChipSx(active: boolean): SxProps<Theme> {
  return theme => ({
    display: 'inline-flex',
    alignItems: 'center',
    px: '12px',
    py: '6px',
    borderRadius: BORDER_RADIUS.pill,
    border: active ? '2px solid' : '1px solid',
    borderColor: active
      ? 'primary.main'
      : theme.palette.greyscale.controlBorder,
    bgcolor: active ? 'primary.main' : 'transparent',
    color: active
      ? theme.palette.primary.contrastText
      : theme.palette.greyscale.body,
    cursor: 'pointer',
    fontSize: rem(13),
    fontWeight: active ? 600 : 400,
    lineHeight: rem(20),
    transition: 'all 0.15s ease',
    outline: 'none',
    // Keyboard focus only; ButtonBase adds .Mui-focusVisible (2.4.7).
    '&:focus-visible, &.Mui-focusVisible': {
      outline: '2px solid',
      outlineColor: 'primary.main',
      outlineOffset: 2,
    },
    '&:hover': {
      borderColor: 'primary.main',
      color: active ? theme.palette.primary.contrastText : 'primary.main',
    },
  });
}

/** A toggle-chip button styled with `filterChipSx`. */
export function FilterChip({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <Box
      component="button"
      type="button"
      aria-pressed={active}
      onClick={onClick}
      sx={filterChipSx(active)}
    >
      {children}
    </Box>
  );
}

/** Shared Select styling for filter drawer dropdowns (Figma Input/Dropdown). */
export const filterDrawerSelectSx: SxProps<Theme> = theme => ({
  borderRadius: BORDER_RADIUS.sm,
  fontSize: rem(14),
  lineHeight: rem(22),
  '& .MuiOutlinedInput-notchedOutline': {
    borderRadius: BORDER_RADIUS.sm,
    borderColor: theme.palette.greyscale.border,
  },
  '& .MuiSelect-select': {
    py: '10px',
    pl: '16px',
    pr: '32px',
    minHeight: 24,
    boxSizing: 'border-box',
  },
  '& .MuiInputLabel-root': {
    fontSize: rem(12),
    lineHeight: rem(18),
    color: theme.palette.greyscale.subtitle,
  },
  '& .MuiInputLabel-shrink': {
    color: theme.palette.greyscale.subtitle,
  },
});

/** Shared TextField styling for filter drawer autocomplete/text inputs. */
export const filterDrawerTextFieldSx: SxProps<Theme> = theme => ({
  '& .MuiOutlinedInput-root': {
    borderRadius: BORDER_RADIUS.sm,
    fontSize: theme.typography.body2.fontSize,
  },
  '& .MuiOutlinedInput-input': {
    padding: `${theme.spacing(2.5)} ${theme.spacing(1.75)}`,
  },
});
