'use client';

import React from 'react';
import Box from '@mui/material/Box';
import { SxProps, Theme } from '@mui/material/styles';
import { FilterButton } from '@/components/common/FilterButton';
import { SearchPill } from '@/components/common/SearchPill';
import { tertiaryButtonSx } from '@/components/common/tertiaryButtonSx';
import {
  BORDER_RADIUS,
  GRID_CARD_INSET,
  GRID_TOOLBAR_MIN_HEIGHT,
} from '@/styles/theme';
import { rem } from '@/styles/theme-constants';
import { SkeletonSlot } from '@/components/loading/SkeletonMode';

export interface ToolbarPillTab {
  label: string;
  value: string;
  icon?: React.ReactNode;
}

export interface GridToolbarProps {
  searchQuery: string;
  onSearchChange: (value: string) => void;
  searchPlaceholder?: string;
  searchWidth?: number;
  /** When true, the search pill grows to fill remaining toolbar width. */
  searchFullWidth?: boolean;
  onFilterClick?: (event: React.MouseEvent<HTMLButtonElement>) => void;
  hasActiveFilters?: boolean;
  /** Number of active filters to display on the filter button badge */
  activeFilterCount?: number;
  /** Extra controls right after the filter button, e.g. a view switch. */
  leadingContent?: React.ReactNode;
  middleContent?: React.ReactNode;
  rightContent?: React.ReactNode;
  /** When false, hides the search pill (e.g. insights empty state toolbar). */
  showSearch?: boolean;
  sx?: SxProps<Theme>;
}

/** Toolbar row styling for card-directory pages (no grid border). */
export const directoryToolbarSx: SxProps<Theme> = {
  mb: 3,
  px: 0,
  py: 0,
  borderBottom: 'none',
  minHeight: 'auto',
  gap: '20px',
};

/** Spread on directory toolbars: their layout and search width. */
export const directoryToolbarProps = {
  sx: directoryToolbarSx,
  /** Figma Toolbar 841:38547 — Searchfield width */
  searchWidth: 288,
} as const satisfies Pick<GridToolbarProps, 'sx' | 'searchWidth'>;

export interface PrimarySegmentedPillsProps {
  tabs: ToolbarPillTab[];
  mode: 'single' | 'multi';
  activeValue?: string;
  selectedValues?: string[];
  onSingleChange?: (value: string) => void;
  onMultiChange?: (values: string[]) => void;
  /** Tab value that clears multi-select (e.g. "All"). */
  clearValue?: string;
}

export interface ToolbarPillTabsProps {
  tabs: ToolbarPillTab[];
  activeValue: string;
  onChange: (value: string) => void;
}

/** Centered segmented pill tabs used in grid toolbars (type/status filters). */
export function ToolbarPillTabs({
  tabs,
  activeValue,
  onChange,
}: ToolbarPillTabsProps) {
  return (
    <PrimarySegmentedPills
      tabs={tabs}
      mode="single"
      activeValue={activeValue}
      onSingleChange={onChange}
    />
  );
}

/** Primary-bordered segmented pills for directory pages (single or multi-select). */
export function PrimarySegmentedPills({
  tabs,
  mode,
  activeValue = '',
  selectedValues = [],
  onSingleChange,
  onMultiChange,
  clearValue = '',
}: PrimarySegmentedPillsProps) {
  return (
    <Box sx={{ flex: 1, display: 'flex', justifyContent: 'center' }}>
      <SkeletonSlot sx={{ borderRadius: BORDER_RADIUS.pill }}>
        <Box
          sx={{
            display: 'inline-flex',
            // Narrow viewports: segments wrap instead of being clipped
            // (WCAG 1.4.10); a full pill radius would look broken then.
            flexWrap: { xs: 'wrap', sm: 'nowrap' },
            maxWidth: '100%',
            border: '1px solid',
            borderColor: 'primary.main',
            borderRadius: { xs: BORDER_RADIUS.md, sm: BORDER_RADIUS.pill },
            overflow: 'hidden',
          }}
        >
          {tabs.map(({ value, label, icon }, idx) => {
            const isSelected =
              mode === 'single'
                ? activeValue === value
                : value === clearValue
                  ? selectedValues.length === 0
                  : selectedValues.includes(value);

            return (
              <Box
                key={value || 'all'}
                component="button"
                type="button"
                aria-pressed={isSelected}
                onClick={() => {
                  if (mode === 'single') {
                    onSingleChange?.(value);
                    return;
                  }
                  if (value === clearValue) {
                    onMultiChange?.([]);
                    return;
                  }
                  const next = selectedValues.includes(value)
                    ? selectedValues.filter(v => v !== value)
                    : [...selectedValues, value];
                  onMultiChange?.(next);
                }}
                sx={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: '4px',
                  px: '16px',
                  py: '8px',
                  fontSize: rem(14),
                  fontWeight: 700,
                  lineHeight: rem(22),
                  cursor: 'pointer',
                  border: 'none',
                  borderRadius: 0,
                  ...(idx > 0 && {
                    borderLeft: '1px solid',
                    borderColor: 'primary.main',
                  }),
                  bgcolor: isSelected ? 'primary.main' : 'transparent',
                  color: isSelected ? 'primary.contrastText' : 'primary.main',
                  transition: 'background-color 0.15s, color 0.15s',
                  outline: 'none',
                  WebkitTapHighlightColor: 'transparent',
                  '&:focus-visible': {
                    outline: '2px solid',
                    outlineColor: 'primary.main',
                    outlineOffset: -2,
                    zIndex: 1,
                  },
                  '&:hover': {
                    bgcolor: isSelected
                      ? 'primary.dark'
                      : theme => `${theme.palette.primary.main}0f`,
                  },
                  whiteSpace: 'nowrap',
                  '& svg': {
                    fontSize: rem(20),
                  },
                }}
              >
                {icon}
                {label}
              </Box>
            );
          })}
        </Box>
      </SkeletonSlot>
    </Box>
  );
}

/** Toolbar row inside a linked-data card (Figma 1435:46915) — below a card header. */
export const linkedGridToolbarSx: SxProps<Theme> = {
  px: GRID_CARD_INSET,
  pt: 0,
  pb: GRID_CARD_INSET,
  minHeight: 'auto',
  borderBottom: 'none',
};

/** Bleed a grid to SectionCard edges so toolbar/columns/footer share one 30px inset. */
export const sectionCardGridBleedSx: SxProps<Theme> = {
  mx: '-30px',
  width: 'calc(100% + 60px)',
};

/** Shared 30px horizontal inset for grids/tables embedded in a bleeded section card. */
export const SECTION_CARD_GRID_INSET_PX = GRID_CARD_INSET;

/** Table horizontal padding inside a bleeded section-card grid area. */
export const sectionCardGridTableInsetSx: SxProps<Theme> = {
  px: SECTION_CARD_GRID_INSET_PX,
};

/** Clears edge cell padding when the table container already provides horizontal inset. */
export const sectionCardGridTableEdgeCellResetSx: SxProps<Theme> = {
  '& .MuiTableCell-root:first-of-type': {
    pl: 0,
  },
  '& .MuiTableCell-root:last-of-type': {
    pr: 0,
  },
};

/** DataGrid column/footer horizontal inset inside a bleeded section-card grid area. */
export const sectionCardGridDataGridInsetSx: SxProps<Theme> = {
  // DataGrid v7 has no `--first` header class and starts rows with a spacer;
  // see BaseDataGrid for why these selectors are used.
  '&& .MuiDataGrid-columnHeader[aria-colindex="1"]': {
    paddingLeft: SECTION_CARD_GRID_INSET_PX,
  },
  '&& .MuiDataGrid-columnHeader--last': {
    paddingRight: SECTION_CARD_GRID_INSET_PX,
  },
  '&& .MuiDataGrid-cell[aria-colindex="1"]': {
    paddingLeft: SECTION_CARD_GRID_INSET_PX,
  },
  '&& .MuiDataGrid-cell:has(+ .MuiDataGrid-cellEmpty)': {
    paddingRight: SECTION_CARD_GRID_INSET_PX,
  },
};

/** 48px row/header height matching Figma linked-data table rows. */
export const linkedDataGridRowSx: SxProps<Theme> = {
  '& .MuiDataGrid-columnHeaders': {
    minHeight: '48px !important',
    maxHeight: '48px !important',
  },
  '& .MuiDataGrid-columnHeader': {
    minHeight: '48px !important',
    maxHeight: '48px !important',
  },
  '& .MuiDataGrid-row': {
    minHeight: '48px !important',
    maxHeight: '48px !important',
  },
  '& .MuiDataGrid-cell': {
    minHeight: '48px !important',
    maxHeight: '48px !important',
    fontSize: rem(14),
    lineHeight: rem(22),
  },
  '& .MuiDataGrid-columnHeaderTitle': {
    fontSize: rem(14),
    lineHeight: rem(22),
  },
};

/**
 * Shared toolbar row for BaseDataGrid: filter button, search pill, optional middle/right slots.
 */
export function GridToolbar({
  searchQuery,
  onSearchChange,
  searchPlaceholder = 'Search…',
  searchWidth = 240,
  searchFullWidth = false,
  onFilterClick,
  hasActiveFilters = false,
  activeFilterCount,
  leadingContent,
  middleContent,
  rightContent,
  showSearch = true,
  sx,
}: GridToolbarProps) {
  // Figma grid-card default: 30px all around. Directory pages and drawers
  // that render the toolbar outside a grid border override px/py via `sx`
  // (e.g. `directoryToolbarSx`).
  const baseSx: SxProps<Theme> = {
    display: 'flex',
    alignItems: 'center',
    // Wraps on narrow viewports instead of pushing the page sideways.
    flexWrap: 'wrap',
    gap: 1.5,
    px: GRID_CARD_INSET,
    py: GRID_CARD_INSET,
    minHeight: GRID_TOOLBAR_MIN_HEIGHT,
  };

  return (
    <Box sx={[baseSx, ...(Array.isArray(sx) ? sx : sx ? [sx] : [])]}>
      {onFilterClick ? (
        <SkeletonSlot>
          <FilterButton
            onClick={onFilterClick}
            hasActiveFilters={hasActiveFilters}
            activeFilterCount={activeFilterCount}
          />
        </SkeletonSlot>
      ) : null}
      {leadingContent}
      {showSearch ? (
        searchFullWidth ? (
          <Box sx={{ flex: 1, minWidth: 0 }}>
            <SearchPill
              value={searchQuery}
              onChange={onSearchChange}
              placeholder={searchPlaceholder}
              width="100%"
            />
          </Box>
        ) : (
          <SkeletonSlot sx={{ borderRadius: BORDER_RADIUS.pill }}>
            <SearchPill
              value={searchQuery}
              onChange={onSearchChange}
              placeholder={searchPlaceholder}
              width={searchWidth}
            />
          </SkeletonSlot>
        )
      ) : null}
      {middleContent}
      {!middleContent && !searchFullWidth && showSearch && (
        <Box sx={{ flex: 1 }} />
      )}
      {!middleContent && !searchFullWidth && !showSearch && (
        <Box sx={{ flex: 1 }} />
      )}
      {rightContent ? (
        <Box
          sx={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            gap: 0.5,
            // DataGrid's Columns, Density and Export buttons: the only text
            // buttons here that open a menu.
            '& .MuiButton-text[aria-haspopup="menu"]': tertiaryButtonSx,
          }}
        >
          {rightContent}
        </Box>
      ) : null}
    </Box>
  );
}

export default GridToolbar;
