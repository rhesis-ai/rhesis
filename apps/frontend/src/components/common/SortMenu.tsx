'use client';

import * as React from 'react';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Menu from '@mui/material/Menu';
import MenuItem from '@mui/material/MenuItem';
import SortIcon from '@mui/icons-material/SortOutlined';
import { SkeletonSlot } from '@/components/loading/SkeletonMode';

interface SortMenuProps<T extends string> {
  value: T;
  options: readonly { value: T; label: string }[];
  onChange: (value: T) => void;
}

/** "Sort by" for a card directory, which has no column headers to click. */
export default function SortMenu<T extends string>({
  value,
  options,
  onChange,
}: SortMenuProps<T>) {
  const id = React.useId();
  const [anchor, setAnchor] = React.useState<HTMLElement | null>(null);
  const open = Boolean(anchor);
  const current = `Sort by: ${options.find(option => option.value === value)?.label}`;
  return (
    <>
      <SkeletonSlot>
        <Button
          id={`${id}-button`}
          variant="text"
          startIcon={<SortIcon />}
          aria-label={current}
          title={current}
          aria-haspopup="menu"
          aria-expanded={open}
          aria-controls={open ? `${id}-menu` : undefined}
          onClick={event => setAnchor(event.currentTarget)}
        >
          {/* In between, the full label would push the button to a row of its own. */}
          <Box
            component="span"
            sx={{ display: { xs: 'inline', md: 'none', xl: 'inline' } }}
          >
            {current}
          </Box>
          <Box
            component="span"
            sx={{ display: { xs: 'none', md: 'inline', xl: 'none' } }}
          >
            Sort
          </Box>
        </Button>
      </SkeletonSlot>
      <Menu
        id={`${id}-menu`}
        anchorEl={anchor}
        open={open}
        onClose={() => setAnchor(null)}
        slotProps={{ list: { 'aria-labelledby': `${id}-button` } }}
      >
        {options.map(option => (
          <MenuItem
            key={option.value}
            role="menuitemradio"
            aria-checked={option.value === value}
            selected={option.value === value}
            onClick={() => {
              onChange(option.value);
              setAnchor(null);
            }}
          >
            {option.label}
          </MenuItem>
        ))}
      </Menu>
    </>
  );
}
