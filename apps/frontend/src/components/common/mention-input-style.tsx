/** The look of a text field with @mentions, shared by annotations and a judge's question. */

import * as React from 'react';
import { Box, useTheme, type Theme } from '@mui/material';
import { alpha } from '@mui/material/styles';

export function mentionInputStyle(
  theme: Theme,
  { minRows, borderColor }: { minRows: number; borderColor: string }
) {
  const verticalPadding = theme.spacing(1.5);
  // The theme's line height may already carry a unit (e.g. "1.375rem"); adding "em" to
  // that made the calc invalid, so the field collapsed to a single line.
  const bodyLineHeight = theme.typography.body2.lineHeight;
  const rowHeight =
    typeof bodyLineHeight === 'number' ? `${bodyLineHeight}em` : bodyLineHeight;
  const minHeight = `calc(${minRows} * ${rowHeight} + ${verticalPadding} * 2)`;
  // Fixed border width (color-only change on focus) avoids the 1px layout
  // shift that previously caused a visible jump when the field gained focus.
  const borderWidth = theme.spacing(0.25);

  return {
    control: {
      fontSize: theme.typography.body1.fontSize,
      fontFamily: theme.typography.fontFamily,
      minHeight,
    },
    input: {
      padding: `${theme.spacing(1.5)} ${theme.spacing(1.75)}`,
      border: `${borderWidth} solid ${borderColor}`,
      borderRadius: `${theme.shape.borderRadius}px`,
      outline: 'none',
      fontSize: theme.typography.body2.fontSize,
      fontFamily: theme.typography.fontFamily,
      lineHeight: String(theme.typography.body2.lineHeight),
      color: theme.palette.text.primary,
      backgroundColor: 'transparent',
      overflow: 'auto',
      minHeight,
    },
    highlighter: {
      padding: `${theme.spacing(1.5)} ${theme.spacing(1.75)}`,
      border: `${borderWidth} solid transparent`,
      borderRadius: `${theme.shape.borderRadius}px`,
      fontSize: theme.typography.body2.fontSize,
      fontFamily: theme.typography.fontFamily,
      lineHeight: String(theme.typography.body2.lineHeight),
      minHeight,
      pointerEvents: 'none' as const,
    },
    suggestions: {
      backgroundColor: 'transparent',
      borderRadius: `${theme.shape.borderRadius * 2}px`,
      overflow: 'hidden',
      zIndex: theme.zIndex.modal + 1,
      list: {
        backgroundColor: 'transparent',
        border: 'none',
        padding: 0,
        margin: 0,
        listStyleType: 'none',
      },
    },
    '&multiLine': {
      control: {
        minHeight,
      },
      input: {
        minHeight,
        overflow: 'auto',
      },
      highlighter: {
        minHeight,
        pointerEvents: 'none' as const,
      },
    },
  };
}

export function MentionSuggestions({
  children,
}: {
  children: React.ReactNode;
}) {
  const theme = useTheme();
  return (
    <Box
      sx={{
        py: 0.5,
        maxHeight: theme.spacing(30),
        overflow: 'auto',
        border: 1,
        borderColor: 'divider',
        backgroundColor: theme.palette.background.paper,
        borderRadius: `${theme.shape.borderRadius * 2}px`,
        boxShadow: [
          `0 0 ${theme.spacing(1)} ${alpha(theme.palette.primary.main, theme.palette.action.selectedOpacity * 2)}`,
          `0 0 ${theme.spacing(3)} ${alpha(theme.palette.primary.main, theme.palette.action.selectedOpacity)}`,
        ].join(', '),
        '&::-webkit-scrollbar': {
          width: theme.spacing(0.75),
        },
        '&::-webkit-scrollbar-thumb': {
          background: theme.palette.divider,
          borderRadius: theme.shape.borderRadius,
        },
      }}
    >
      {children}
    </Box>
  );
}
