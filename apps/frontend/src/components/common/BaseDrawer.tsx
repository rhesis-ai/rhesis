'use client';

import * as React from 'react';
import {
  Drawer,
  Box,
  Typography,
  Button,
  Stack,
  CircularProgress,
  Tooltip,
} from '@mui/material';
import { BACKDROP_COLORS } from '@/styles/theme';
import {
  drawerFooterCancelButtonSx,
  drawerFooterDeleteButtonSx,
  drawerFooterSaveButtonSx,
  DRAWER_WIDTH,
} from '@/components/common/drawerFormFieldSx';
import { rem } from '@/styles/theme-constants';
import DrawerResizeHandle, {
  useDrawerResize,
} from '@/components/common/DrawerResizeHandle';

export interface BaseDrawerProps {
  open: boolean;
  onClose: () => void;
  /** Shown as the header, and names the dialog (also when `showHeader` is off). */
  title: string;
  titleIcon?: React.ReactNode;
  children: React.ReactNode;
  loading?: boolean;
  onSave?: () => void;
  /** Disable the save button (button remains visible) */
  saveDisabled?: boolean;
  /** When set, the save button renders disabled with this as its tooltip. */
  saveDisabledReason?: string;
  /** A plain string renders as the usual red error line. Pass a node (e.g.
   * `<QuotaNotice>`) for a gate that isn't a failure -- `approaching` and
   * `pastIncluded` zones aren't errors and shouldn't render in error red. */
  error?: React.ReactNode;
  /** Id for a string `error`, so the field it's about can point at it. */
  errorId?: string;
  saveButtonText?: string;
  /** Save button text while `loading`. */
  loadingText?: string;
  /** One line beside the footer buttons, e.g. what the save button will do. */
  footerSummary?: React.ReactNode;
  /** Optional data-tour attribute for onboarding (save button). */
  saveDataTour?: string;
  closeButtonText?: string;
  /** Shows a Back button before the save button, for multi-step drawers. */
  onBack?: () => void;
  onDelete?: () => void;
  deleteButtonText?: string;
  deleteDisabled?: boolean;
  width?: number | string;
  showHeader?: boolean;
  anchor?: 'left' | 'right';
  /** `form` — scrollable stacked sections; `fill` — full-height workspace (traces, test results). */
  contentLayout?: 'form' | 'fill';
  /** Drops the paper's padding and gap, for a fill workspace that draws its own chrome. */
  disablePadding?: boolean;
  /**
   * Lets the left edge be dragged (or moved with the arrow keys) to change the
   * width. Starts at `width` when that is a percentage, else at 75%.
   */
  resizable?: boolean;
  /**
   * Keeps the closed drawer's content in the page. Off for a drawer a page mounts in
   * several places, whose closed copies would repeat its title and fields.
   */
  keepMounted?: boolean;
}

// Utility function to filter out duplicates and invalid entries
export function filterUniqueValidOptions<
  T extends { id: string | number; name: string },
>(options: T[]): T[] {
  // First, filter out entries with empty or invalid names
  const validOptions = options.filter(
    option =>
      option &&
      option.name &&
      typeof option.name === 'string' &&
      option.name.trim() !== ''
  );

  // Then remove duplicates based on both id and name
  const seen = new Set();
  return validOptions.filter(option => {
    const key = `${option.id}-${option.name}`;
    if (seen.has(key)) {
      return false;
    }
    seen.add(key);
    return true;
  });
}

export default function BaseDrawer({
  open,
  onClose,
  title,
  titleIcon,
  children,
  loading = false,
  onSave,
  saveDisabled = false,
  saveDisabledReason,
  error,
  errorId,
  saveButtonText = 'Save Changes',
  loadingText = 'Executing...',
  footerSummary,
  saveDataTour,
  closeButtonText = 'Cancel',
  onBack,
  onDelete,
  deleteButtonText = 'Delete',
  deleteDisabled = false,
  width = DRAWER_WIDTH,
  showHeader = true,
  anchor = 'right',
  contentLayout = 'form',
  disablePadding = false,
  resizable = false,
  keepMounted = true,
}: BaseDrawerProps) {
  const initialPercent =
    typeof width === 'string' && width.endsWith('%') ? parseFloat(width) : 75;
  const resize = useDrawerResize(initialPercent);
  const paperWidth = resizable ? `${resize.widthPercent}%` : width;
  const hasFooter = !!(closeButtonText || onSave || onDelete || error);
  const isFillLayout = contentLayout === 'fill';
  const paperRef = React.useRef<HTMLDivElement>(null);
  const titleId = React.useId();

  // A failed save marks fields invalid but leaves focus on the button, so a
  // screen reader user hears nothing. Move focus to the first invalid field,
  // where its label and error are read (WCAG 3.3.1).
  const handleSave = onSave
    ? () => {
        onSave();
        window.setTimeout(() => {
          paperRef.current
            ?.querySelector<HTMLElement>('[aria-invalid="true"]')
            ?.focus();
        }, 0);
      }
    : undefined;

  const saveButton = (
    <Button
      variant="contained"
      onClick={handleSave}
      disabled={loading || saveDisabled || !!saveDisabledReason}
      {...(saveDataTour ? { 'data-tour': saveDataTour } : {})}
      startIcon={
        loading ? <CircularProgress size={16} color="inherit" /> : undefined
      }
      sx={drawerFooterSaveButtonSx}
    >
      {loading ? loadingText : saveButtonText}
    </Button>
  );

  return (
    <Drawer
      anchor={anchor}
      open={open}
      onClose={onClose}
      variant="temporary"
      ModalProps={{ keepMounted }}
      PaperProps={{
        ref: paperRef,
        role: 'dialog',
        'aria-modal': true,
        // A drawer without a header still needs a name, so its title labels it directly.
        ...(showHeader && title
          ? { 'aria-labelledby': titleId }
          : { 'aria-label': title }),
        sx: {
          // Full width on narrow viewports so the form reflows (WCAG 1.4.10).
          width: { xs: '100%', sm: paperWidth },
          maxWidth: '100%',
          display: 'flex',
          flexDirection: 'column',
          p: disablePadding ? 0 : { xs: 2, sm: '30px' },
          gap: disablePadding ? 0 : { xs: 3, sm: '40px' },
          boxSizing: 'border-box',
        },
      }}
      sx={{
        '& .MuiBackdrop-root': {
          backgroundColor: BACKDROP_COLORS.create,
        },
      }}
    >
      {/* Absolutely placed, so it sits on the paper's edge outside its padding and gap. */}
      {resizable && <DrawerResizeHandle {...resize} />}

      {/* Title row — no border, no close button */}
      {showHeader && (
        <Box sx={{ flexShrink: 0 }}>
          <Stack direction="row" alignItems="center" spacing={1}>
            {titleIcon}
            <Typography
              id={titleId}
              sx={{
                fontSize: rem(23),
                fontWeight: 700,
                lineHeight: rem(27.6),
                color: theme => theme.palette.greyscale.title,
              }}
            >
              {title}
            </Typography>
          </Stack>
        </Box>
      )}

      {/* Form content — scrollable, 40px gap between child rows.
          pt: '10px' gives room for MUI floating labels (which translate -9px up)
          so they aren't clipped by the overflowY container. */}
      <Box
        sx={{
          flex: 1,
          minHeight: 0,
          overflowY: isFillLayout ? 'hidden' : 'auto',
          display: 'flex',
          flexDirection: 'column',
          gap: isFillLayout ? 0 : '40px',
          pt: isFillLayout ? 0 : '10px',
        }}
      >
        {children}
      </Box>

      {/* Bottom toolbar — only rendered when there is something to show */}
      {hasFooter && (
        <Box sx={{ flexShrink: 0 }}>
          {error &&
            (typeof error === 'string' ? (
              <Typography
                id={errorId}
                role="alert"
                color="error"
                variant="body2"
                sx={{ mb: 1.5 }}
              >
                {error}
              </Typography>
            ) : (
              <Box role="alert" sx={{ mb: 1.5 }}>
                {error}
              </Box>
            ))}
          <Box
            sx={{
              display: 'flex',
              flexWrap: 'wrap',
              alignItems: 'center',
              justifyContent: 'flex-end',
              gap: 1.25,
            }}
          >
            {footerSummary && (
              <Typography
                variant="body2"
                color="text.secondary"
                role="status"
                aria-live="polite"
                sx={{ flex: 1, minWidth: 0 }}
              >
                {footerSummary}
              </Typography>
            )}
            {closeButtonText && (
              <Button
                variant="outlined"
                onClick={onClose}
                disabled={loading}
                sx={drawerFooterCancelButtonSx}
              >
                {closeButtonText}
              </Button>
            )}
            {onDelete && (
              <Button
                variant="outlined"
                color="error"
                onClick={onDelete}
                disabled={loading || deleteDisabled}
                sx={drawerFooterDeleteButtonSx}
              >
                {deleteButtonText}
              </Button>
            )}
            {onBack && (
              <Button
                variant="outlined"
                onClick={onBack}
                disabled={loading}
                sx={drawerFooterCancelButtonSx}
              >
                Back
              </Button>
            )}
            {onSave &&
              (saveDisabledReason ? (
                <Tooltip title={saveDisabledReason} describeChild>
                  {/* A disabled button takes no focus or hover, so the span carries the
                    tooltip for keyboard and pointer users alike. */}
                  <Box
                    component="span"
                    tabIndex={0}
                    sx={{ display: 'inline-flex', cursor: 'not-allowed' }}
                  >
                    {saveButton}
                  </Box>
                </Tooltip>
              ) : (
                saveButton
              ))}
          </Box>
        </Box>
      )}
    </Drawer>
  );
}
