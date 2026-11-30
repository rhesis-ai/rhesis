'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { Box } from '@mui/material';

const MIN_PERCENT = 30;
const MAX_PERCENT = 95;
/** How far one arrow key press moves the edge. */
const KEY_STEP_PERCENT = 5;

const clamp = (percent: number) =>
  Math.min(Math.max(percent, MIN_PERCENT), MAX_PERCENT);

/**
 * Width of a right-hand drawer, as a share of the viewport, that its left edge
 * can be dragged (or moved with the arrow keys) to change.
 */
export function useDrawerResize(initialPercent: number) {
  const [widthPercent, setWidthPercent] = useState(clamp(initialPercent));
  const [isResizing, setIsResizing] = useState(false);

  useEffect(() => {
    if (!isResizing) return;
    const handleMove = (e: MouseEvent) => {
      setWidthPercent(
        clamp(((window.innerWidth - e.clientX) / window.innerWidth) * 100)
      );
    };
    const handleUp = () => setIsResizing(false);
    document.addEventListener('mousemove', handleMove);
    document.addEventListener('mouseup', handleUp);
    // Put back whatever the body had, not just empty strings.
    const { userSelect, cursor } = document.body.style;
    document.body.style.userSelect = 'none';
    document.body.style.cursor = 'ew-resize';
    return () => {
      document.removeEventListener('mousemove', handleMove);
      document.removeEventListener('mouseup', handleUp);
      document.body.style.userSelect = userSelect;
      document.body.style.cursor = cursor;
    };
  }, [isResizing]);

  const onMouseDown = useCallback((e: React.MouseEvent) => {
    e.preventDefault();
    setIsResizing(true);
  }, []);

  // The edge is on the left, so Left widens the drawer and Right narrows it.
  const onKeyDown = useCallback((e: React.KeyboardEvent) => {
    const delta =
      e.key === 'ArrowLeft'
        ? KEY_STEP_PERCENT
        : e.key === 'ArrowRight'
          ? -KEY_STEP_PERCENT
          : 0;
    if (!delta) return;
    e.preventDefault();
    setWidthPercent(prev => clamp(prev + delta));
  }, []);

  return { widthPercent, isResizing, onMouseDown, onKeyDown };
}

interface DrawerResizeHandleProps {
  widthPercent: number;
  isResizing: boolean;
  onMouseDown: (e: React.MouseEvent) => void;
  onKeyDown: (e: React.KeyboardEvent) => void;
}

/** The draggable left edge of a resizable drawer; also a focusable separator. */
export default function DrawerResizeHandle({
  widthPercent,
  isResizing,
  onMouseDown,
  onKeyDown,
}: DrawerResizeHandleProps) {
  return (
    <Box
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize drawer"
      aria-valuemin={MIN_PERCENT}
      aria-valuemax={MAX_PERCENT}
      aria-valuenow={Math.round(widthPercent)}
      tabIndex={0}
      onMouseDown={onMouseDown}
      onKeyDown={onKeyDown}
      sx={{
        // A full-width drawer on a narrow screen has nothing to resize.
        display: { xs: 'none', sm: 'block' },
        position: 'absolute',
        left: 0,
        top: 0,
        bottom: 0,
        width: theme => theme.spacing(0.75),
        cursor: 'ew-resize',
        zIndex: 10,
        outline: 'none',
        '&::after': {
          content: '""',
          position: 'absolute',
          left: 0,
          top: 0,
          bottom: 0,
          width: theme => theme.spacing(0.375),
          backgroundColor: theme =>
            isResizing ? theme.palette.primary.main : 'transparent',
          transition: theme =>
            isResizing ? 'none' : theme.transitions.create('background-color'),
        },
        '&:hover::after, &:focus-visible::after': {
          backgroundColor: theme => theme.palette.primary.main,
        },
      }}
    />
  );
}
