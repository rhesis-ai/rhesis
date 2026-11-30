'use client';

import React, {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
} from 'react';
import { Box, IconButton, Tooltip } from '@mui/material';
import type { SxProps, Theme } from '@mui/material/styles';
import { gridClasses, type GridColDef, type GridRowId } from '@mui/x-data-grid';
import type { SvgIconComponent } from '@mui/icons-material';
import { EditIcon, DeleteIcon } from '@/components/icons';
import { rem } from '@/styles/theme-constants';

export const ROW_ACTIONS_CLASS = 'row-actions';

interface RowActionsHoverContextValue {
  hoveredRowId: GridRowId | null;
  setHoveredRowId: React.Dispatch<React.SetStateAction<GridRowId | null>>;
}

const RowActionsHoverContext =
  createContext<RowActionsHoverContextValue | null>(null);

/** Wrap a DataGrid that uses `createRowActionsColumn` (done automatically in BaseDataGrid). */
export function RowActionsHoverProvider({
  children,
}: {
  children: React.ReactNode;
}) {
  const [hoveredRowId, setHoveredRowId] = useState<GridRowId | null>(null);
  const value = useMemo(
    () => ({ hoveredRowId, setHoveredRowId }),
    [hoveredRowId]
  );
  return (
    <RowActionsHoverContext.Provider value={value}>
      {children}
    </RowActionsHoverContext.Provider>
  );
}

function useRowActionsHovered(rowId: GridRowId): boolean {
  const ctx = useContext(RowActionsHoverContext);
  // Outside a provider (unit-test mocks, legacy grids): keep actions visible.
  if (!ctx) return true;
  return String(ctx.hoveredRowId) === String(rowId);
}

/** Pointer handlers for the DataGrid root — tracks which row is hovered. */
export function useRowActionsGridRootProps(): {
  onMouseMove: (event: React.MouseEvent) => void;
  onMouseLeave: () => void;
} {
  const ctx = useContext(RowActionsHoverContext);
  const setHoveredRowId = ctx?.setHoveredRowId;

  const onMouseMove = useCallback(
    (event: React.MouseEvent) => {
      if (!setHoveredRowId) return;
      const rowEl = (event.target as HTMLElement).closest(
        `.${gridClasses.row}`
      );
      const nextId = rowEl?.getAttribute('data-id') ?? null;
      setHoveredRowId(prev => (String(prev) === nextId ? prev : nextId));
    },
    [setHoveredRowId]
  );

  const onMouseLeave = useCallback(() => {
    setHoveredRowId?.(null);
  }, [setHoveredRowId]);

  return useMemo(
    () => ({ onMouseMove, onMouseLeave }),
    [onMouseMove, onMouseLeave]
  );
}

const rowActionsRevealSelectors = [
  `& .${gridClasses.row}:hover`,
  `& .${gridClasses.row}.Mui-hovered`,
  `& .${gridClasses.row}:focus-within`,
  `& .${gridClasses.cell}[data-field="actions"]:hover`,
].join(', ');

/**
 * CSS fallback for grids that render `ROW_ACTIONS_CLASS` manually. Grids using
 * `createRowActionsColumn` inside BaseDataGrid get JS row-hover tracking
 * automatically and do not need to pass this sx.
 */
export const rowActionsHoverSx: SxProps<Theme> = {
  [`& .${ROW_ACTIONS_CLASS}`]: {
    opacity: 0,
    pointerEvents: 'none',
    transition: 'opacity 0.15s ease',
  },
  [`${rowActionsRevealSelectors} .${ROW_ACTIONS_CLASS}`]: {
    opacity: 1,
    pointerEvents: 'auto',
  },
};

interface RowActionsCellProps {
  rowId: GridRowId;
  children: React.ReactNode;
}

function RowActionsCell({ rowId, children }: RowActionsCellProps) {
  const visible = useRowActionsHovered(rowId);
  return (
    <Box
      className={ROW_ACTIONS_CLASS}
      style={{
        opacity: visible ? 1 : 0,
        pointerEvents: visible ? 'auto' : 'none',
      }}
      sx={{
        display: 'flex',
        gap: '4px',
        justifyContent: 'center',
        alignItems: 'center',
        width: '100%',
        transition: 'opacity 0.15s ease',
      }}
    >
      {children}
    </Box>
  );
}

/** An entity-specific action rendered between the edit and delete icons. */
export interface RowExtraAction {
  key: string;
  icon: SvgIconComponent;
  tooltip: string;
  onClick: (id: string, row: Record<string, unknown>) => void;
  /** Return false to hide the action for this row. Defaults to always visible. */
  can?: (row: Record<string, unknown>) => boolean;
  /** Icon hover color. Defaults to `primary.dark`, like edit. */
  hoverColor?: 'primary.main' | 'primary.dark' | 'warning.main' | 'error.main';
}

interface RowActionsColumnOptions {
  onEdit?: (id: string, row: Record<string, unknown>) => void;
  onDelete?: (id: string, row: Record<string, unknown>) => void;
  /** Return false to hide the edit button for this row. Defaults to always visible. */
  canEdit?: (row: Record<string, unknown>) => boolean;
  canDelete?: (row: Record<string, unknown>) => boolean;
  /** Entity-specific actions (cancel a run, refresh a token, …). */
  extraActions?: RowExtraAction[];
  width?: number;
  editTooltip?: string;
  deleteTooltip?: string;
  deleteIcon?: SvgIconComponent;
}

// Blue whenever the row shows them (they only appear on row hover), like the
// grid's buttons; the hovered icon darkens, or turns red for a destructive one.
const actionIconButtonSx = (hoverColor: string) => ({
  p: 0.5,
  color: 'primary.main',
  '&:hover': {
    color: hoverColor,
    bgcolor: 'action.hover',
  },
});

/**
 * Creates a header-less trailing column showing edit / extra / delete icons
 * revealed on row hover. Pass handlers as needed; each entry only renders when
 * its `can*` predicate returns true (defaults to always-true if omitted).
 */
export function createRowActionsColumn({
  onEdit,
  onDelete,
  canEdit,
  canDelete,
  extraActions,
  width = 100,
  editTooltip = 'Edit',
  deleteTooltip = 'Delete',
  deleteIcon: DeleteIconComponent = DeleteIcon,
}: RowActionsColumnOptions): GridColDef {
  return {
    field: 'actions',
    headerName: 'Actions',
    width,
    sortable: false,
    hideable: false,
    disableColumnMenu: true,
    align: 'center',
    headerAlign: 'center',
    renderCell: params => {
      const id = String(params.id);
      const row = params.row as Record<string, unknown>;
      const showEdit = onEdit && (!canEdit || canEdit(row));
      const showDelete = onDelete && (!canDelete || canDelete(row));

      return (
        <RowActionsCell rowId={params.id}>
          {showEdit && (
            <Tooltip title={editTooltip}>
              <IconButton
                size="small"
                onClick={e => {
                  e.stopPropagation();
                  onEdit(id, row);
                }}
                sx={actionIconButtonSx('primary.dark')}
              >
                <EditIcon sx={{ fontSize: rem(18) }} />
              </IconButton>
            </Tooltip>
          )}
          {extraActions?.map(action => {
            if (action.can && !action.can(row)) return null;
            const ActionIcon = action.icon;
            return (
              <Tooltip key={action.key} title={action.tooltip}>
                <IconButton
                  size="small"
                  onClick={e => {
                    e.stopPropagation();
                    action.onClick(id, row);
                  }}
                  sx={actionIconButtonSx(action.hoverColor ?? 'primary.dark')}
                >
                  <ActionIcon sx={{ fontSize: rem(18) }} />
                </IconButton>
              </Tooltip>
            );
          })}
          {showDelete && (
            <Tooltip title={deleteTooltip}>
              <IconButton
                size="small"
                onClick={e => {
                  e.stopPropagation();
                  onDelete(id, row);
                }}
                sx={actionIconButtonSx('error.main')}
              >
                <DeleteIconComponent sx={{ fontSize: rem(18) }} />
              </IconButton>
            </Tooltip>
          )}
        </RowActionsCell>
      );
    },
  };
}
