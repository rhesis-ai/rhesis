'use client';

import React from 'react';
import Box from '@mui/material/Box';
import IconButton from '@mui/material/IconButton';
import InputBase from '@mui/material/InputBase';
import CloseIcon from '@mui/icons-material/Close';
import SearchIcon from '@mui/icons-material/SearchOutlined';
import { BORDER_RADIUS } from '@/styles/theme';
import { rem } from '@/styles/theme-constants';

export interface SearchPillProps {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  width?: number | string;
  disabled?: boolean;
}

const CLEAR_CLASS = 'search-pill-clear';

/**
 * Figma-aligned pill-shaped search field (Frontend, node 772:3436).
 *
 * At rest it is a grey pill. Hovered or focused it turns white with a primary
 * border, and with text in it shows a clear button. Disabled, the search
 * button greys out too. The search button itself is decorative: it focuses
 * the input, since the grid searches as you type.
 */
export function SearchPill({
  value,
  onChange,
  placeholder = 'Search…',
  width = 288,
  disabled = false,
}: SearchPillProps) {
  const inputRef = React.useRef<HTMLInputElement>(null);
  const active = {
    bgcolor: 'background.paper',
    borderColor: 'primary.main',
  };

  return (
    <Box
      sx={{
        display: 'flex',
        alignItems: 'center',
        gap: '10px',
        // The same grey pill in a grid card and on a directory page's background.
        bgcolor: theme => theme.palette.greyscale.surface2,
        // Always 1px so the hover border doesn't shift the layout. Transparent at
        // rest in light mode; in dark mode the grey matches the page, so the
        // pill needs its edge to show.
        border: '1px solid',
        borderColor: theme =>
          theme.palette.mode === 'dark'
            ? theme.palette.greyscale.border
            : 'transparent',
        borderRadius: '30px', // Intentional: elongated search pill shape
        height: 38,
        pl: '16px',
        pr: '4px',
        width,
        maxWidth: '100%',
        flexShrink: 0,
        transition: theme =>
          theme.transitions.create(['background-color', 'border-color']),
        ...(!disabled && {
          '&:hover, &:focus-within': active,
          [`&:hover .${CLEAR_CLASS}, &:focus-within .${CLEAR_CLASS}`]: {
            display: 'inline-flex',
          },
        }),
      }}
    >
      <InputBase
        inputRef={inputRef}
        value={value}
        onChange={e => onChange(e.target.value)}
        placeholder={placeholder}
        disabled={disabled}
        inputProps={{ 'aria-label': placeholder }}
        sx={{
          flex: 1,
          fontSize: rem(14),
          color: theme => theme.palette.greyscale.body,
          '& input::placeholder': {
            // Dark mode's border grey is nearly invisible as text.
            color: theme =>
              theme.palette.mode === 'dark'
                ? theme.palette.greyscale.subtitle
                : theme.palette.greyscale.border,
            opacity: 1,
          },
        }}
      />
      {value && !disabled && (
        <IconButton
          className={CLEAR_CLASS}
          aria-label="Clear search"
          size="small"
          onClick={() => {
            onChange('');
            inputRef.current?.focus();
          }}
          // Shown only while the pill is hovered or focused (see the container).
          sx={{
            display: 'none',
            p: 0.25,
            color: theme => theme.palette.greyscale.subtitle,
          }}
        >
          <CloseIcon sx={{ fontSize: rem(18) }} />
        </IconButton>
      )}
      {/* Decorative: hidden from assistive tech and not a real button, but a
          mouse click on it still focuses the input. */}
      <Box
        component="span"
        aria-hidden
        onClick={() => {
          if (!disabled) inputRef.current?.focus();
        }}
        sx={{
          display: 'inline-flex',
          alignItems: 'center',
          justifyContent: 'center',
          bgcolor: disabled
            ? theme => theme.palette.greyscale.border
            : 'primary.main',
          color: 'primary.contrastText',
          borderRadius: BORDER_RADIUS.pill,
          border: 'none',
          p: '9px',
          width: 30,
          height: 30,
          flexShrink: 0,
          cursor: disabled ? 'default' : 'pointer',
          ...(!disabled && { '&:hover': { bgcolor: 'primary.dark' } }),
        }}
      >
        <SearchIcon sx={{ fontSize: rem(18) }} />
      </Box>
    </Box>
  );
}

export default SearchPill;
