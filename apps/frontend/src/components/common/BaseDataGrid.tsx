import React, {
  useState,
  useEffect,
  useLayoutEffect,
  useCallback,
  useRef,
} from 'react';
import {
  Box,
  Typography,
  Paper,
  styled,
  useTheme,
  Select,
  MenuItem,
  CircularProgress,
  Menu,
  alpha,
  Checkbox,
  Tooltip,
  type CheckboxProps,
} from '@mui/material';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import IconButton from '@mui/material/IconButton';
import {
  DataGrid,
  GridColDef,
  GridPaginationModel,
  GridRowModel,
  GridDensity,
  GridRowSelectionModel,
  useGridApiRef,
  useGridApiContext,
  useGridSelector,
  gridPaginationModelSelector,
  gridRowCountSelector,
  GridSortModel,
  GridInitialState,
  GridRowParams,
  type GridCellParams,
  GRID_CHECKBOX_SELECTION_FIELD,
  GRID_CHECKBOX_SELECTION_COL_DEF,
  gridClasses,
  type GridCallbackDetails,
  type GridColumnGroupingModel,
} from '@mui/x-data-grid';
import type { SxProps, Theme } from '@mui/material/styles';
import { useRouter } from 'next/navigation';
import ArrowBackIosNewIcon from '@mui/icons-material/ArrowBackIosNew';
import ArrowForwardIosIcon from '@mui/icons-material/ArrowForwardIos';
import { useGridStateStorage } from '@/hooks/useGridStateStorage';
import {
  RowActionsHoverProvider,
  useRowActionsGridRootProps,
} from '@/components/common/createRowActionsColumn';
import { BORDER_RADIUS, ELEVATION } from '@/styles/theme';
import { HIGHLIGHTED_ROW_CLASS } from '@/constants/notifications';
import { rem } from '@/styles/theme-constants';
import {
  SkeletonSlot,
  useSkeletonMode,
} from '@/components/loading/SkeletonMode';
import { showsPagination } from '@/constants/pagination';

/**
 * Shared "grid card" look — the bordered, rounded, shadowed Paper every grid
 * page wraps its toolbar + DataGrid (+ alerts, selection banners, etc.) in.
 * Exported so grid components that need more inside the card than just the
 * DataGrid (and so pass `disablePaperWrapper`) can reuse the exact same sx
 * instead of re-declaring it.
 */
export const GRID_PAPER_SX = {
  width: '100%',
  borderRadius: BORDER_RADIUS.md,
  boxShadow: ELEVATION.xs,
  border: (theme: Theme) => `1px solid ${theme.palette.greyscale.border}`,
  overflow: 'hidden',
} as const;

interface BaseDataGridProps {
  columns: GridColDef[];
  /** Header groups spanning several columns, e.g. to separate a case from a run. */
  columnGroupingModel?: GridColumnGroupingModel;
  rows: GridRowModel[];
  loading?: boolean;
  getRowId?: (row: GridRowModel) => string | number;
  onRowClick?: (params: GridRowParams) => void;
  /** Per-row extra CSS class, e.g. to gently highlight a row with an unseen notification. */
  getRowClassName?: (params: GridRowParams) => string;
  density?: GridDensity;
  sx?: SxProps<Theme>;
  disableMultipleRowSelection?: boolean;
  // Selection related props
  checkboxSelection?: boolean;
  disableRowSelectionOnClick?: boolean;
  onRowSelectionModelChange?: (selectionModel: GridRowSelectionModel) => void;
  rowSelectionModel?: GridRowSelectionModel;
  /** Keep selected ids that aren't among the loaded rows (e.g. beyond the first page fetched). */
  keepNonExistentRowsSelected?: boolean;
  /**
   * Per-row predicate that gates checkbox selection. Useful when some
   * rows in a grid aren't deletable (e.g. always-on overlay rows or
   * inline draft rows) and shouldn't appear "selectable" in a bulk
   * delete workflow. When omitted, every row is selectable — the MUI
   * default.
   */
  isRowSelectable?: (params: GridRowParams) => boolean;
  /**
   * Tooltip shown on row checkboxes that `isRowSelectable` disabled — without
   * it a greyed-out checkbox gives no reason, e.g. "Only the owner can delete
   * this test run".
   */
  rowSelectionDisabledTooltip?: string;
  // Server-side sorting props
  sortingMode?: 'client' | 'server';
  sortModel?: GridSortModel;
  onSortModelChange?: (
    model: GridSortModel,
    details: GridCallbackDetails
  ) => void;
  // Link related props
  linkPath?: string;
  linkField?: string;
  /**
   * Derive a detail-page URL from a row. When provided, grid rows support
   * right-click → "Open in new tab", middle-click, and Cmd/Ctrl+click in
   * addition to the standard left-click navigation. Falls back to
   * `linkPath`/`linkField` if not set.
   */
  getRowUrl?: (row: GridRowModel) => string | undefined;
  // Server-side pagination props
  serverSidePagination?: boolean;
  totalRows?: number;
  // Pagination props
  paginationModel?: GridPaginationModel;
  onPaginationModelChange?: (model: GridPaginationModel) => void;
  pageSizeOptions?: number[];
  // Custom toolbar slot rendered inside the DataGrid (receives no props — read context)
  toolbarSlot?: React.ComponentType;
  // Styling props
  disablePaperWrapper?: boolean;
  /**
   * Inset the content and row dividers 30px from the grid's edges (default).
   * Turn off when the grid sits in a card that already pads its content.
   */
  contentInset?: boolean;
  /** Hide column resize handles (enabled by default). */
  disableColumnResize?: boolean;
  /**
   * Grow the grid to fit all rows (no internal vertical scroll). Default true.
   * Set false to give the grid a fixed/flex height so its rows scroll
   * internally and the header + pagination footer stay pinned.
   */
  autoHeight?: boolean;
  // Initial state props
  initialState?: GridInitialState;
  // State persistence props
  persistState?: boolean;
  storageKey?: string;
  hideFooter?: boolean;
  /**
   * Hide rows-per-page selector when total row count is below this value.
   * Set to 0 to always show the selector. Default: 10.
   */
  hideRowsPerPageBelow?: number;
}

/**
 * Reconcile a persisted column order with the current column definitions.
 *
 * Without this, a column added to `columns` after a user already has a
 * persisted `orderedFields` is appended at the end by MUI (it isn't in the
 * saved order). This keeps the user's relative ordering for known fields while
 * slotting any brand-new field next to the neighbour it's defined after.
 */
function reconcileOrderedFields(
  persistedOrder: string[],
  columnFields: string[]
): string[] {
  const columnFieldSet = new Set(columnFields);
  const present = new Set(
    persistedOrder.filter(field => columnFieldSet.has(field))
  );
  let result = persistedOrder.filter(field => columnFieldSet.has(field));

  // Insert columns that are not in the persisted order yet.
  columnFields.forEach((field, idx) => {
    if (present.has(field)) return;

    let insertAfter: string | null = null;
    for (let i = idx - 1; i >= 0; i--) {
      if (present.has(columnFields[i])) {
        insertAfter = columnFields[i];
        break;
      }
    }

    let insertIndex: number;
    if (insertAfter !== null) {
      insertIndex = result.indexOf(insertAfter) + 1;
    } else {
      const firstPresentColField = columnFields.find(f => present.has(f));
      insertIndex = firstPresentColField
        ? result.indexOf(firstPresentColField)
        : result.length;
    }

    result.splice(insertIndex, 0, field);
    present.add(field);
  });

  // Actions must stay trailing — hover styles and column virtualization assume it.
  if (columnFields.includes('actions')) {
    result = result.filter(field => field !== 'actions');
    result.push('actions');
  }

  return result;
}

/** The 30px edge inset plus the checkbox button, so the next column follows closely. */
const INSET_CHECKBOX_COLUMN_WIDTH = 60;

/**
 * Places the selection checkbox column explicitly, widened to carry the grid's
 * left inset (see the `cellCheckbox[aria-colindex="1"]` rule). DataGrid uses a
 * checkbox column found in `columns` instead of adding its own.
 */
export function withInsetCheckboxColumn(
  columns: GridColDef[],
  checkboxSelection: boolean
): GridColDef[] {
  if (
    !checkboxSelection ||
    columns.some(c => c.field === GRID_CHECKBOX_SELECTION_FIELD)
  ) {
    return columns;
  }
  return [
    {
      ...GRID_CHECKBOX_SELECTION_COL_DEF,
      width: INSET_CHECKBOX_COLUMN_WIDTH,
    },
    ...columns,
  ];
}

function RowActionsHoverGrid({
  enabled,
  children,
}: {
  enabled: boolean;
  children: (rowActionsRootProps?: {
    onMouseMove: (event: React.MouseEvent) => void;
    onMouseLeave: () => void;
  }) => React.ReactNode;
}) {
  if (!enabled) {
    return <>{children(undefined)}</>;
  }

  return (
    <RowActionsHoverProvider>
      <RowActionsHoverGridInner>{children}</RowActionsHoverGridInner>
    </RowActionsHoverProvider>
  );
}

function RowActionsHoverGridInner({
  children,
}: {
  children: (rowActionsRootProps: {
    onMouseMove: (event: React.MouseEvent) => void;
    onMouseLeave: () => void;
  }) => React.ReactNode;
}) {
  const rowActionsRootProps = useRowActionsGridRootProps();
  return <>{children(rowActionsRootProps)}</>;
}

/** Fields that stay at a fixed width while other columns grow to fill the grid. */
const FIXED_WIDTH_COLUMN_FIELDS = new Set(['actions']);

function isFixedWidthColumn(col: GridColDef): boolean {
  const field = String(col.field);
  return (
    FIXED_WIDTH_COLUMN_FIELDS.has(field) ||
    field.startsWith('__') ||
    col.flex === 0
  );
}

/**
 * Normalize column sizing for BaseDataGrid.
 * - Explicit `flex` columns grow proportionally.
 * - `width` without `flex` is treated as a fixed cap (`maxWidth`).
 * - Unsized columns receive `flex: 1` to absorb remaining grid width.
 * - When no column would receive flex, the first non-fixed column is
 *   promoted to `flex: 1` so the grid always fills its container.
 */
export function applyFlexColumnSizing(columns: GridColDef[]): GridColDef[] {
  const mapped = columns.map(col => {
    const field = String(col.field);
    const normalized =
      field === 'actions' ? { ...col, hideable: false } : { ...col };

    if (isFixedWidthColumn(normalized) || normalized.flex != null) {
      return normalized;
    }

    if (normalized.maxWidth != null) {
      return normalized;
    }

    if (normalized.width != null) {
      return {
        ...normalized,
        maxWidth: normalized.width,
      };
    }

    return {
      ...normalized,
      flex: 1,
      minWidth: normalized.minWidth ?? 50,
    };
  });

  const hasFlexColumn = mapped.some(col => col.flex != null && col.flex > 0);
  if (!hasFlexColumn) {
    const idx = columns.findIndex(
      (orig, i) =>
        !isFixedWidthColumn(mapped[i]) &&
        orig.width != null &&
        orig.maxWidth == null
    );
    if (idx !== -1) {
      const { maxWidth: _mw, ...rest } = mapped[idx];
      mapped[idx] = {
        ...rest,
        flex: 1,
        minWidth: rest.minWidth ?? rest.width ?? 50,
      };
    }
  }

  return mapped;
}

/** Room for a two- or three-line header title when titles wrap. */
const WRAPPED_HEADER_HEIGHT = 72;

// Create a styled version of DataGrid with Figma-aligned borders and headers
const StyledDataGrid = styled(DataGrid)(({ theme }) => ({
  border: 'none',
  '--DataGrid-containerBackground': theme.palette.background.paper,
  // Column header: white bg, bold text, bottom divider matching Figma
  '& .MuiDataGrid-columnHeaders': {
    backgroundColor: theme.palette.background.paper,
    fontWeight: 'bold',
  },
  '& .MuiDataGrid-columnHeaderTitle': {
    fontWeight: 700,
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
  },
  '& .MuiDataGrid-columnHeader': {
    fontWeight: 'bold',
  },
  // Right-align header titles for numeric columns to match cell alignment
  '& .MuiDataGrid-columnHeader--alignRight .MuiDataGrid-columnHeaderTitle': {
    textAlign: 'right',
    width: '100%',
  },
  // Every header reads name, then sort arrow. DataGrid reverses right-aligned
  // headers, which put the arrow before the name.
  '& .MuiDataGrid-columnHeader--alignRight .MuiDataGrid-columnHeaderDraggableContainer, & .MuiDataGrid-columnHeader--alignRight .MuiDataGrid-columnHeaderTitleContainer':
    {
      flexDirection: 'row',
      justifyContent: 'flex-end',
    },
  // 1px column dividers; resizing still widens the one under the pointer.
  '& .MuiDataGrid-columnSeparator:not(:hover):not(.MuiDataGrid-columnSeparator--resizing) .MuiDataGrid-iconSeparator rect':
    {
      width: 1,
      x: 11.5,
    },
  '& .MuiDataGrid-cell': {
    display: 'flex',
    alignItems: 'center',
    overflow: 'hidden',
    borderColor: theme.palette.greyscale.border,
  },
  // Clip typography in cells — avoids breaking chip/stack renderers (I1)
  '& .MuiDataGrid-cell .MuiTypography-root': {
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
    maxWidth: '100%',
  },
  // Numeric cells right-align by default (MUI sets align="right" on type:"number")
  '& .MuiDataGrid-cell--textRight': {
    justifyContent: 'flex-end',
  },
  // The inset below; `contentInset={false}` sets it to 0 for a grid that sits
  // inside a card with its own padding.
  '--grid-inset': theme.spacing(3.75),
  // Figma: the table's content and its row dividers sit 30px in from the card
  // edges, flush with the toolbar's filter button and the pagination footer.
  //
  // DataGrid v7 starts each row with a `cellOffsetLeft` spacer and ends it with
  // an empty filler cell, and gives the first header no `--first` class, so
  // `:first-child` / `--first` match nothing. `aria-colindex` marks the first
  // real column; the last data cell is the one before the filler.
  '&& .MuiDataGrid-columnHeader[aria-colindex="1"]': {
    paddingLeft: 'var(--grid-inset)',
  },
  '&& .MuiDataGrid-columnHeader--last': {
    paddingRight: 'var(--grid-inset)',
  },
  '&& .MuiDataGrid-cell[aria-colindex="1"]': {
    paddingLeft: 'var(--grid-inset)',
  },
  '&& .MuiDataGrid-cell:has(+ .MuiDataGrid-cellEmpty)': {
    paddingRight: 'var(--grid-inset)',
  },
  // A leading checkbox column is the first column: its box sits on the 30px line
  // (the checkbox button's own padding is subtracted).
  '&& .MuiDataGrid-cellCheckbox[aria-colindex="1"], && .MuiDataGrid-columnHeaderCheckbox[aria-colindex="1"]':
    {
      paddingLeft: `max(0px, calc(var(--grid-inset) - ${theme.spacing(1.125)}))`,
      justifyContent: 'flex-start',
      '& .MuiDataGrid-columnHeaderTitleContainer': {
        justifyContent: 'flex-start',
      },
    },
  // Row dividers are inset like the content: the cells' own top borders are
  // turned off and each row draws one line between the two 30px insets. The
  // first visible row keeps no line, as before.
  '&& .MuiDataGrid-row': {
    '--rowBorderColor': 'transparent',
    position: 'relative',
  },
  '&& .MuiDataGrid-row:not(.MuiDataGrid-row--firstVisible)::before': {
    content: '""',
    position: 'absolute',
    top: 0,
    left: 'var(--grid-inset)',
    right: 'var(--grid-inset)',
    borderTop: `1px solid ${theme.palette.greyscale.border}`,
    pointerEvents: 'none',
  },
  // Hide the trailing filler column once flex columns consume the full width.
  '& .MuiDataGrid-filler': {
    maxWidth: 0,
    minWidth: 0,
    padding: 0,
    border: 'none',
  },
  // Clicking a cell shouldn't draw a ring, but arrow-key navigation must (2.4.7).
  '& .MuiDataGrid-cell:focus': {
    outline: 'none',
  },
  '& .MuiDataGrid-cell:focus-visible, & .MuiDataGrid-columnHeader:focus-visible':
    {
      outline: `2px solid ${theme.palette.primary.main}`,
      outlineOffset: -2,
    },
  '& .MuiDataGrid-row:hover': {
    cursor: 'pointer',
    backgroundColor:
      theme.palette.mode === 'light' ? '#f7f8f9' : 'rgba(255,255,255,0.04)',
  },
  // Faint row separator above the footer
  '& .MuiDataGrid-footerContainer': {
    borderTop: `1px solid ${theme.palette.mode === 'light' ? '#cdd2da' : theme.palette.divider}`,
  },
  '& .MuiDataGrid-checkboxInput': {
    color: theme.palette.primary.main,
    '&.Mui-checked, &.MuiCheckbox-indeterminate': {
      color: theme.palette.primary.main,
    },
  },
}));

// Context to pass pageSizeOptions into the DataGrid footer slot
const PaginationSizeContext = React.createContext<number[]>([10, 25, 50]);

/** When row count is below this value, hide the rows-per-page selector in the footer. */
const HideRowsPerPageBelowContext = React.createContext<number | undefined>(
  undefined
);

/** MUI X's default row and column-header heights, and the density multipliers. */
const MUI_ROW_HEIGHT = 52;
const MUI_COLUMN_HEADER_HEIGHT = 56;
const DENSITY_FACTOR: Record<GridDensity, number> = {
  compact: 0.7,
  standard: 1,
  comfortable: 1.3,
};
const DEFAULT_PAGE_SIZE = 25;

function FigmaPaginationFooter() {
  const theme = useTheme();
  const textColor = theme.palette.greyscale.body;
  const mutedBorderColor = theme.palette.greyscale.border;
  const rowsPerPageLabelId = React.useId();

  const apiRef = useGridApiContext();
  const paginationModel = useGridSelector(apiRef, gridPaginationModelSelector);
  const rowCount = useGridSelector(apiRef, gridRowCountSelector);
  const pageSizeOptions = React.useContext(PaginationSizeContext);
  const hideRowsPerPageBelow = React.useContext(HideRowsPerPageBelowContext);

  const { page, pageSize } = paginationModel;
  if (!showsPagination(rowCount, page)) return null;
  const from = rowCount === 0 ? 0 : page * pageSize + 1;
  const to = Math.min((page + 1) * pageSize, rowCount);
  const isFirst = page === 0;
  const isLast = rowCount === 0 || to >= rowCount;
  const showRowsPerPage =
    (hideRowsPerPageBelow ?? 0) <= 0 || rowCount >= (hideRowsPerPageBelow ?? 0);

  const navBtnSx = (active: boolean): SxProps<Theme> => ({
    border: '2px solid',
    borderColor: active ? 'primary.main' : mutedBorderColor,
    borderRadius: BORDER_RADIUS.sm,
    p: '9px',
    width: 38,
    height: 38,
    flexShrink: 0,
    color: active ? 'primary.main' : mutedBorderColor,
    '&.Mui-disabled': {
      borderColor: mutedBorderColor,
      color: mutedBorderColor,
      opacity: 1,
    },
    '&:hover': {
      bgcolor: active ? 'rgba(0, 128, 175, 0.06)' : 'transparent',
    },
    '& .MuiSvgIcon-root': { fontSize: rem(16) },
  });

  return (
    <Box
      sx={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: showRowsPerPage ? 'space-between' : 'flex-end',
        px: '30px',
        py: '16px',
      }}
    >
      {showRowsPerPage ? (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: '15px' }}>
          <Typography
            id={rowsPerPageLabelId}
            sx={{
              fontSize: rem(12),
              fontWeight: 600,
              color: textColor,
              whiteSpace: 'nowrap',
            }}
          >
            Rows per page:
          </Typography>
          <Select
            labelId={rowsPerPageLabelId}
            value={pageSize}
            onChange={e =>
              apiRef.current.setPaginationModel({
                page: 0,
                pageSize: Number(e.target.value),
              })
            }
            variant="standard"
            disableUnderline
            sx={{
              fontSize: rem(14),
              fontWeight: 700,
              color: textColor,
              '& .MuiSelect-icon': { color: textColor },
              // No underline, so without this keyboard focus is invisible.
              '& .MuiSelect-select:focus-visible': {
                outline: `2px solid ${theme.palette.primary.main}`,
                outlineOffset: 2,
                borderRadius: BORDER_RADIUS.xs,
              },
            }}
          >
            {pageSizeOptions.map(opt => (
              <MenuItem key={opt} value={opt} sx={{ fontSize: rem(14) }}>
                {opt}
              </MenuItem>
            ))}
          </Select>
        </Box>
      ) : null}

      {/* Prev / range / Next */}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: '30px' }}>
        <SkeletonSlot>
          <IconButton
            onClick={() =>
              apiRef.current.setPaginationModel({ page: page - 1, pageSize })
            }
            disabled={isFirst}
            aria-label="Previous page"
            sx={navBtnSx(!isFirst)}
          >
            <ArrowBackIosNewIcon />
          </IconButton>
        </SkeletonSlot>

        <SkeletonSlot variant="text">
          <Typography
            sx={{
              fontSize: rem(12),
              fontWeight: 600,
              color: textColor,
              whiteSpace: 'nowrap',
            }}
          >
            {from}–{to} of {rowCount}
          </Typography>
        </SkeletonSlot>

        <SkeletonSlot>
          <IconButton
            onClick={() =>
              apiRef.current.setPaginationModel({ page: page + 1, pageSize })
            }
            disabled={isLast}
            aria-label="Next page"
            sx={navBtnSx(!isLast)}
          >
            <ArrowForwardIosIcon />
          </IconButton>
        </SkeletonSlot>
      </Box>
    </Box>
  );
}

export default function BaseDataGrid({
  columns,
  columnGroupingModel,
  rows,
  loading = false,
  getRowId,
  onRowClick,
  getRowClassName,
  density,
  sx: _sx,
  disableMultipleRowSelection,
  checkboxSelection = false,
  disableRowSelectionOnClick,
  onRowSelectionModelChange,
  rowSelectionModel,
  keepNonExistentRowsSelected,
  isRowSelectable,
  rowSelectionDisabledTooltip,
  sortingMode = 'client',
  sortModel,
  onSortModelChange,
  linkPath,
  linkField = 'id',
  getRowUrl,
  serverSidePagination = false,
  totalRows,
  paginationModel,
  onPaginationModelChange,
  pageSizeOptions = [10, 25, 50],
  toolbarSlot,
  disablePaperWrapper = false,
  contentInset = true,
  disableColumnResize = false,
  autoHeight = true,
  initialState,
  persistState = false,
  storageKey,
  hideFooter = false,
  hideRowsPerPageBelow = 10,
}: BaseDataGridProps) {
  // In a route's loading view the grid draws placeholder rows in its own columns.
  const skeleton = useSkeletonMode();
  const theme = useTheme();
  const router = useRouter();
  const apiRef = useGridApiRef();

  const gridColumns = React.useMemo(() => {
    const sized = withInsetCheckboxColumn(
      applyFlexColumnSizing(columns),
      checkboxSelection
    );
    if (!skeleton) return sized;
    // A loading view shows no column names either: each header is a
    // placeholder as wide as its label, and the sort and menu icons wait.
    return sized.map(column => ({
      ...column,
      sortable: false,
      disableColumnMenu: true,
      renderHeader: () => (
        <SkeletonSlot variant="text">
          <span>{column.headerName ?? column.field}</span>
        </SkeletonSlot>
      ),
    }));
  }, [columns, skeleton, checkboxSelection]);

  const hasActionsColumn = gridColumns.some(col => col.field === 'actions');

  // Grid state persistence
  const {
    initialState: persistedState,
    saveGridState,
    isLoaded: isPersistedStateLoaded,
  } = useGridStateStorage({
    storageKey,
  });

  // Merge persisted state with any passed initialState
  // IMPORTANT: Persisted state takes precedence because it represents user's explicit choices
  // The passed initialState is only used as a fallback for values not in persisted state
  const mergedInitialState = React.useMemo(() => {
    if (!persistState) return initialState;
    if (!persistedState && !initialState) return undefined;
    if (!persistedState) return initialState;
    if (!initialState) return persistedState;

    // Deep merge: initialState as base, persistedState overrides (user's saved preferences win)
    return {
      ...initialState,
      ...persistedState,
      columns: {
        ...initialState.columns,
        ...persistedState.columns,
        // Deep merge columnVisibilityModel: persisted values override initial values
        columnVisibilityModel: {
          ...initialState.columns?.columnVisibilityModel,
          ...persistedState.columns?.columnVisibilityModel,
          ...(hasActionsColumn && { actions: true }),
        },
        // Deep merge orderedFields only if persisted (user reordered columns).
        // Reconcile against the current columns so a newly added column lands
        // next to its defined neighbour instead of being appended at the end.
        ...(persistedState.columns?.orderedFields && {
          orderedFields: reconcileOrderedFields(
            persistedState.columns.orderedFields,
            columns.map(col => col.field)
          ),
        }),
        // Deep merge dimensions only if persisted (user resized columns)
        ...(persistedState.columns?.dimensions && {
          dimensions: {
            ...initialState.columns?.dimensions,
            ...persistedState.columns.dimensions,
          },
        }),
      },
      sorting: {
        ...initialState.sorting,
        ...persistedState.sorting,
      },
      filter: {
        ...initialState.filter,
        ...persistedState.filter,
      },
      pagination: {
        ...initialState.pagination,
        ...persistedState.pagination,
      },
      // Density: persisted overrides initial
      ...(persistedState.density && { density: persistedState.density }),
    };
  }, [persistState, persistedState, initialState, columns, hasActionsColumn]);

  // Save state callback - memoized to avoid unnecessary re-subscriptions
  const handleStateChange = useCallback(() => {
    if (persistState && apiRef.current) {
      saveGridState(apiRef);
    }
  }, [persistState, apiRef, saveGridState]);

  // Safe mounting implementation internal to the component
  const isMountedRef = useRef(false);
  const [isInitialized, setIsInitialized] = useState(false);

  // Initialization effect — runs before paint (useLayoutEffect) so the
  // ready-gate below never actually reaches the screen on a normal mount;
  // a setTimeout(0)-delayed useEffect would let the browser paint the
  // fallback spinner first, then swap to the grid, causing a visible flash.
  useLayoutEffect(() => {
    isMountedRef.current = true;
    setIsInitialized(true);

    return () => {
      isMountedRef.current = false;
    };
  }, []);

  // Wait for initialization and persisted state to be loaded before rendering DataGrid
  // This ensures initialState is correctly set before the grid mounts
  const isReady = isInitialized && (!persistState || isPersistedStateLoaded);

  // `flex` columns can render at a stale width until MUI re-measures after
  // mount (known MUI issue, see mui/mui-x#3212, #19243) — wait two frames
  // before revealing so that snap isn't visible.
  const [columnsMeasured, setColumnsMeasured] = useState(false);
  useLayoutEffect(() => {
    if (!isReady) {
      setColumnsMeasured(false);
      return;
    }
    let secondFrame = 0;
    const firstFrame = requestAnimationFrame(() => {
      secondFrame = requestAnimationFrame(() => setColumnsMeasured(true));
    });
    return () => {
      cancelAnimationFrame(firstFrame);
      cancelAnimationFrame(secondFrame);
    };
  }, [isReady]);

  // Subscribe to state change events for persistence
  useEffect(() => {
    if (!persistState || !isInitialized || !apiRef.current) return;

    const api = apiRef.current;

    // Subscribe to relevant state change events
    const unsubscribeColumnVisibility = api.subscribeEvent(
      'columnVisibilityModelChange',
      handleStateChange
    );
    const unsubscribeColumnOrder = api.subscribeEvent(
      'columnOrderChange',
      handleStateChange
    );
    const unsubscribeColumnResize = api.subscribeEvent(
      'columnWidthChange',
      handleStateChange
    );
    const unsubscribeSortModel = api.subscribeEvent(
      'sortModelChange',
      handleStateChange
    );
    const unsubscribeFilterModel = api.subscribeEvent(
      'filterModelChange',
      handleStateChange
    );
    const unsubscribeDensity = api.subscribeEvent(
      'densityChange',
      handleStateChange
    );
    const unsubscribePagination = api.subscribeEvent(
      'paginationModelChange',
      handleStateChange
    );

    return () => {
      unsubscribeColumnVisibility();
      unsubscribeColumnOrder();
      unsubscribeColumnResize();
      unsubscribeSortModel();
      unsubscribeFilterModel();
      unsubscribeDensity();
      unsubscribePagination();
    };
  }, [persistState, isInitialized, apiRef, handleStateChange]);

  const [contextMenu, setContextMenu] = useState<{
    mouseX: number;
    mouseY: number;
    url: string;
  } | null>(null);

  const resolveRowUrl = useCallback(
    (params: GridRowParams): string | undefined => {
      if (getRowUrl) return getRowUrl(params.row);
      if (linkPath) {
        const fieldValue = params.row[linkField];
        return fieldValue ? `${linkPath}/${fieldValue}` : undefined;
      }
      return undefined;
    },
    [getRowUrl, linkPath, linkField]
  );

  const handleRowClickWithLink = (
    params: GridRowParams,
    event?: { metaKey: boolean; ctrlKey: boolean }
  ) => {
    const url = resolveRowUrl(params);

    if (url && event && (event.metaKey || event.ctrlKey)) {
      window.open(url, '_blank', 'noopener,noreferrer');
      return;
    }

    if (onRowClick) {
      onRowClick(params);
      return;
    }

    if (url) {
      router.push(url);
    }
  };

  // Enter on a focused cell opens the row, as a click does (2.1.1).
  const handleCellKeyDown = (
    params: GridCellParams,
    event: React.KeyboardEvent
  ) => {
    if (event.key !== 'Enter' || params.cellMode === 'edit') return;
    // Focus is on a control inside the cell (checkbox, action button).
    if (event.target !== event.currentTarget) return;
    if (
      params.field === GRID_CHECKBOX_SELECTION_FIELD ||
      params.field === 'actions'
    )
      return;
    event.preventDefault();
    handleRowClickWithLink(apiRef.current.getRowParams(params.id), event);
  };

  const handleContainerContextMenu = useCallback(
    (event: React.MouseEvent<HTMLDivElement>) => {
      const rowEl = (event.target as HTMLElement).closest(
        '[data-id]'
      ) as HTMLElement | null;
      if (!rowEl) return;

      const rowId = rowEl.dataset.id;
      if (!rowId) return;

      const row = apiRef.current.getRow(rowId);
      if (!row) return;

      const url = resolveRowUrl({ id: rowId, row } as GridRowParams);
      if (!url) return;

      event.preventDefault();
      setContextMenu({ mouseX: event.clientX, mouseY: event.clientY, url });
    },
    [resolveRowUrl, apiRef]
  );

  const handleContainerAuxClick = useCallback(
    (event: React.MouseEvent<HTMLDivElement>) => {
      if (event.button !== 1) return;
      const rowEl = (event.target as HTMLElement).closest(
        '[data-id]'
      ) as HTMLElement | null;
      if (!rowEl) return;

      const rowId = rowEl.dataset.id;
      if (!rowId) return;

      const row = apiRef.current.getRow(rowId);
      if (!row) return;

      const url = resolveRowUrl({ id: rowId, row } as GridRowParams);
      if (!url) return;

      event.preventDefault();
      window.open(url, '_blank', 'noopener,noreferrer');
    },
    [resolveRowUrl, apiRef]
  );

  // Row checkbox that explains why it is disabled. MUI marks a row's checkbox
  // disabled from `isRowSelectable` but offers no way to say why, and the
  // checkbox itself swallows pointer events while disabled — hence the span.
  const TooltipCheckbox = React.useMemo(() => {
    if (!rowSelectionDisabledTooltip) return undefined;
    return React.forwardRef<HTMLButtonElement, CheckboxProps>(
      function RowSelectionCheckbox(props, ref) {
        const checkbox = <Checkbox {...props} ref={ref} />;
        // baseCheckbox also renders the columns panel, where `disabled` means
        // "column can't be hidden" — only selection checkboxes carry this class.
        const isSelectionCheckbox = props.className?.includes(
          gridClasses.checkboxInput
        );
        // The header's select-all is disabled for a different reason
        // (disableMultipleRowSelection), so it gets no tooltip. Unlike the
        // class above, this name is internal to MUI: if it ever changes, a
        // disabled header checkbox picks up the row wording, which is the
        // worst that happens.
        const isHeaderCheckbox =
          (props.inputProps as { name?: string } | undefined)?.name ===
          'select_all_rows';
        if (!props.disabled || !isSelectionCheckbox || isHeaderCheckbox) {
          return checkbox;
        }
        return (
          <Tooltip title={rowSelectionDisabledTooltip}>
            <span style={{ display: 'inline-flex' }}>{checkbox}</span>
          </Tooltip>
        );
      }
    );
  }, [rowSelectionDisabledTooltip]);

  if (!isReady) {
    return (
      <Box
        sx={{ width: '100%', display: 'flex', justifyContent: 'center', p: 4 }}
      >
        <CircularProgress />
      </Box>
    );
  }

  // Consolidated slots — computed once, used in both DataGrid render paths
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const resolvedSlots: Record<string, React.ComponentType<any>> = {};
  if (!hideFooter) {
    resolvedSlots.footer = FigmaPaginationFooter;
  }
  if (toolbarSlot) {
    resolvedSlots.toolbar = toolbarSlot;
  }
  if (TooltipCheckbox) {
    resolvedSlots.baseCheckbox = TooltipCheckbox;
  }

  const wrapText = Boolean(theme.palette.accessibilityMode);

  const dataGridSx: SxProps<Theme> = [
    !contentInset && { '--grid-inset': '0px' },
    // A loading view holds one page of rows, so the card is as tall as the
    // page it stands in for. Auto height would size an empty grid at two rows,
    // and the skeleton overlay draws rows to fill the measured area.
    skeleton && {
      // The active sort's arrow would still show beside a placeholder header;
      // MUI sets the sorted column's container back to visible.
      '& .MuiDataGrid-iconButtonContainer': { display: 'none' },
      '& .MuiDataGrid-main': {
        // The main area holds the column header row as well as the rows.
        minHeight:
          ((paginationModel?.pageSize ?? DEFAULT_PAGE_SIZE) * MUI_ROW_HEIGHT +
            MUI_COLUMN_HEADER_HEIGHT) *
          DENSITY_FACTOR[density ?? 'standard'],
      },
    },
    // Accessibility mode: headers and cells wrap instead of truncating, so
    // larger text spacing never hides text (WCAG 1.4.12); rows grow to fit.
    wrapText && {
      '& .MuiDataGrid-columnHeaderTitle': {
        whiteSpace: 'normal',
        lineHeight: 1.25,
        overflow: 'visible',
      },
      // A single word wider than its column breaks rather than overflows.
      '& .MuiDataGrid-cell': {
        whiteSpace: 'normal',
        overflowWrap: 'anywhere',
        py: 1,
      },
      '& .MuiDataGrid-cell .MuiTypography-root': {
        whiteSpace: 'normal',
        overflowWrap: 'anywhere',
      },
    },
    // Toolbar/footer are siblings of .MuiDataGrid-main, so they stay visible.
    !columnsMeasured && {
      '& .MuiDataGrid-main': { visibility: 'hidden' },
    },
    disableColumnResize && {
      '& .MuiDataGrid-columnSeparator': {
        display: 'none',
      },
    },
    {
      [`& .${HIGHLIGHTED_ROW_CLASS}`]: {
        backgroundColor: alpha(theme.palette.primary.main, 0.08),
        transition: 'background-color 0.3s ease',
      },
      [`& .${HIGHLIGHTED_ROW_CLASS}:hover`]: {
        backgroundColor: alpha(theme.palette.primary.main, 0.14),
      },
    },
    ...(Array.isArray(_sx) ? _sx : _sx ? [_sx] : []),
  ].filter(Boolean) as SxProps<Theme>;

  const hasRowUrl = !!(getRowUrl || linkPath);

  return (
    // In a loading view the grid is all placeholders: out of the accessibility
    // tree and focus order, so screen readers don't meet a grid of empty headers.
    <Box inert={skeleton || undefined} sx={{ display: 'contents' }}>
      <RowActionsHoverGrid enabled={hasActionsColumn}>
        {rowActionsRootProps => {
          const grid = (
            <HideRowsPerPageBelowContext.Provider value={hideRowsPerPageBelow}>
              <PaginationSizeContext.Provider value={pageSizeOptions}>
                <StyledDataGrid
                  // Its menu only repeated sorting, which a header click does.
                  disableColumnMenu
                  apiRef={apiRef}
                  rows={rows}
                  columns={gridColumns}
                  {...(columnGroupingModel && { columnGroupingModel })}
                  getRowId={getRowId}
                  {...(autoHeight && !skeleton && { autoHeight: true })}
                  pagination
                  hideFooter={hideFooter}
                  paginationMode={serverSidePagination ? 'server' : 'client'}
                  rowCount={serverSidePagination ? totalRows : undefined}
                  paginationModel={paginationModel}
                  onPaginationModelChange={onPaginationModelChange}
                  pageSizeOptions={pageSizeOptions}
                  checkboxSelection={checkboxSelection}
                  slotProps={{
                    ...(checkboxSelection && {
                      baseCheckbox: { color: 'primary' as const },
                    }),
                    ...(skeleton && {
                      loadingOverlay: {
                        variant: 'skeleton',
                        noRowsVariant: 'skeleton',
                      },
                    }),
                  }}
                  disableVirtualization={false}
                  {...(wrapText && {
                    getRowHeight: () => 'auto' as const,
                    columnHeaderHeight: WRAPPED_HEADER_HEIGHT,
                  })}
                  {...(hasActionsColumn && { columnBufferPx: 500 })}
                  loading={loading}
                  slots={resolvedSlots}
                  sx={dataGridSx}
                  onRowClick={
                    hasRowUrl || onRowClick ? handleRowClickWithLink : undefined
                  }
                  onCellKeyDown={
                    hasRowUrl || onRowClick ? handleCellKeyDown : undefined
                  }
                  disableMultipleRowSelection={disableMultipleRowSelection}
                  {...(density && { density })}
                  {...(mergedInitialState && {
                    initialState: mergedInitialState,
                  })}
                  {...(sortingMode === 'server' && {
                    sortingMode: 'server',
                    sortModel,
                    onSortModelChange,
                  })}
                  {...(onRowSelectionModelChange && {
                    onRowSelectionModelChange,
                  })}
                  {...(rowSelectionModel !== undefined && {
                    rowSelectionModel,
                  })}
                  {...(isRowSelectable && { isRowSelectable })}
                  {...(keepNonExistentRowsSelected && {
                    keepNonExistentRowsSelected,
                  })}
                  {...(getRowClassName && { getRowClassName })}
                  {...(disableRowSelectionOnClick && {
                    disableRowSelectionOnClick,
                  })}
                />
              </PaginationSizeContext.Provider>
            </HideRowsPerPageBelowContext.Provider>
          );

          return (
            <Box
              onContextMenu={hasRowUrl ? handleContainerContextMenu : undefined}
              onAuxClick={hasRowUrl ? handleContainerAuxClick : undefined}
              {...rowActionsRootProps}
            >
              {disablePaperWrapper ? (
                grid
              ) : (
                <Paper elevation={0} sx={GRID_PAPER_SX}>
                  {grid}
                </Paper>
              )}
            </Box>
          );
        }}
      </RowActionsHoverGrid>

      <Menu
        open={contextMenu !== null}
        onClose={() => setContextMenu(null)}
        anchorReference="anchorPosition"
        anchorPosition={
          contextMenu !== null
            ? { top: contextMenu.mouseY, left: contextMenu.mouseX }
            : undefined
        }
      >
        <MenuItem
          onClick={() => {
            if (contextMenu) {
              window.open(contextMenu.url, '_blank', 'noopener,noreferrer');
            }
            setContextMenu(null);
          }}
          sx={{ gap: 1 }}
        >
          <OpenInNewIcon fontSize="small" />
          Open in new tab
        </MenuItem>
      </Menu>
    </Box>
  );
}
