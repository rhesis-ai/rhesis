'use client';

import React, { useRef } from 'react';
import { Box, ButtonBase } from '@mui/material';
import type { DensityMode } from './summary-tokens';
import { BORDER_RADIUS, rem } from '@/styles/theme-constants';

interface DensityControlProps {
  density: DensityMode;
  onChange: (d: DensityMode) => void;
}

const OPTIONS: { value: DensityMode; label: string }[] = [
  { value: 'numbers', label: 'Numbers' },
  { value: 'shape', label: 'Numbers + Shape' },
  { value: 'detail', label: 'Detail' },
];

export default function DensityControl({
  density,
  onChange,
}: DensityControlProps) {
  const buttonRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const focusAndSelect = (index: number) => {
    const wrapped = (index + OPTIONS.length) % OPTIONS.length;
    onChange(OPTIONS[wrapped].value);
    buttonRefs.current[wrapped]?.focus();
  };

  const handleKeyDown = (e: React.KeyboardEvent, index: number) => {
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
      e.preventDefault();
      focusAndSelect(index + 1);
    } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
      e.preventDefault();
      focusAndSelect(index - 1);
    } else if (e.key === 'Home') {
      e.preventDefault();
      focusAndSelect(0);
    } else if (e.key === 'End') {
      e.preventDefault();
      focusAndSelect(OPTIONS.length - 1);
    }
  };

  return (
    <Box
      role="radiogroup"
      aria-label="Verdict grid density"
      // Looks like PrimarySegmentedPills, but stays a radio group: arrow keys
      // move the selection and Tab treats the group as one stop.
      sx={{
        display: 'inline-flex',
        border: 1,
        borderColor: 'primary.main',
        borderRadius: BORDER_RADIUS.pill,
        overflow: 'hidden',
      }}
    >
      {OPTIONS.map((option, index) => {
        const checked = option.value === density;
        return (
          <ButtonBase
            key={option.value}
            ref={el => {
              buttonRefs.current[index] = el;
            }}
            role="radio"
            aria-checked={checked}
            // Roving tabindex: only the checked option is a Tab stop, so
            // Tab enters/exits the group as one stop and arrow keys move
            // selection within it.
            tabIndex={checked ? 0 : -1}
            onClick={() => onChange(option.value)}
            onKeyDown={e => handleKeyDown(e, index)}
            sx={{
              px: '16px',
              py: '8px',
              fontSize: rem(14),
              fontWeight: 700,
              lineHeight: rem(22),
              whiteSpace: 'nowrap',
              color: checked ? 'primary.contrastText' : 'primary.main',
              bgcolor: checked ? 'primary.main' : 'transparent',
              ...(index > 0 && {
                borderLeft: '1px solid',
                borderColor: 'primary.main',
              }),
              transition: 'background-color 0.15s, color 0.15s',
              '&:focus-visible': {
                outline: '2px solid',
                outlineColor: 'primary.main',
                outlineOffset: -2,
                zIndex: 1,
              },
              '&:hover': {
                bgcolor: checked
                  ? 'primary.dark'
                  : theme => `${theme.palette.primary.main}0f`,
              },
            }}
          >
            {option.label}
          </ButtonBase>
        );
      })}
    </Box>
  );
}
