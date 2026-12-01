'use client';

import { useLayoutEffect, useSyncExternalStore } from 'react';
import { Box, Button, CircularProgress, Tooltip } from '@mui/material';
import type { Theme } from '@mui/material/styles';
import EditOutlinedIcon from '@mui/icons-material/EditOutlined';
import { SkeletonSlot } from '@/components/loading/SkeletonMode';
import { BORDER_RADIUS, rem } from '@/styles/theme-constants';

/** Figma Button 1413:8164 — outlined Edit on section cards */
export const sectionEditButtonSx = {
  fontWeight: 700,
  fontSize: rem(14),
  lineHeight: rem(22),
  px: '16px',
  py: '8px',
  borderRadius: BORDER_RADIUS.sm,
  borderWidth: 2,
  borderColor: 'primary.main',
  color: 'primary.main',
  gap: '4px',
  '& .MuiButton-startIcon': {
    marginRight: '4px',
    '& > *:nth-of-type(1)': { fontSize: rem(20) },
  },
  // The theme's outlined hover fills the button and turns the label light;
  // a background set here would keep that light label on a pale fill.
  '&:hover': {
    borderWidth: 2,
    borderColor: 'primary.main',
  },
} as const;

// Type and padding shared by a section's Save and Cancel.
const sectionActionButtonBaseSx = {
  fontWeight: 700,
  fontSize: rem(14),
  lineHeight: rem(22),
  px: '16px',
  py: '8px',
  borderRadius: BORDER_RADIUS.sm,
} as const;

export const sectionContainedButtonSx = {
  ...sectionActionButtonBaseSx,
  // Same 2px edge as the outlined Cancel beside it, so both are one height and
  // the disabled outline below doesn't change the button's size.
  border: '2px solid transparent',
  // Figma's disabled button: grey outline and label. The theme otherwise strips
  // a disabled contained button down to bare text.
  '&.Mui-disabled': {
    bgcolor: 'transparent',
    borderColor: (theme: Theme) => theme.palette.greyscale.border,
    color: (theme: Theme) => theme.palette.greyscale.border,
  },
} as const;

/*
 * Sections being edited right now. A section shows Save/Cancel exactly while it
 * is in edit mode, so those buttons register here; every Edit button disables
 * itself while any section is open, so only one is edited at a time.
 */
let openSectionEditors = 0;
const editorListeners = new Set<() => void>();

function subscribeToEditors(listener: () => void) {
  editorListeners.add(listener);
  return () => {
    editorListeners.delete(listener);
  };
}

function changeOpenEditors(delta: number) {
  openSectionEditors += delta;
  editorListeners.forEach(listener => listener());
}

function useAnotherSectionIsEditing(): boolean {
  return useSyncExternalStore(
    subscribeToEditors,
    () => openSectionEditors > 0,
    () => false
  );
}

export const sectionOutlinedCancelButtonSx = {
  ...sectionActionButtonBaseSx,
  borderWidth: 2,
  '&:hover': { borderWidth: 2 },
} as const;

interface SectionEditButtonProps {
  onClick: () => void;
  disabled?: boolean;
}

export function SectionEditButton({
  onClick,
  disabled,
}: SectionEditButtonProps) {
  const blocked = useAnotherSectionIsEditing();
  return (
    <SkeletonSlot>
      {/* Listeners off rather than unmounting, so the button keeps focus. */}
      <Tooltip
        title={blocked ? 'Finish editing the open section first' : ''}
        disableHoverListener={!blocked}
        disableFocusListener={!blocked}
        disableTouchListener={!blocked}
      >
        {/* A disabled button fires no events, so the tooltip needs a wrapper. */}
        <span>
          <Button
            size="small"
            variant="outlined"
            startIcon={<EditOutlinedIcon sx={{ fontSize: rem(20) }} />}
            onClick={onClick}
            disabled={disabled || blocked}
            sx={sectionEditButtonSx}
          >
            Edit
          </Button>
        </span>
      </Tooltip>
    </SkeletonSlot>
  );
}

interface SectionSaveCancelActionsProps {
  onSave: () => void;
  onCancel: () => void;
  isSaving?: boolean;
  saveDisabled?: boolean;
}

export function SectionSaveCancelActions({
  onSave,
  onCancel,
  isSaving = false,
  saveDisabled = false,
}: SectionSaveCancelActionsProps) {
  // Present only while its section is in edit mode.
  // Layout effect: the other Edit buttons lock before the user can click again.
  useLayoutEffect(() => {
    changeOpenEditors(1);
    return () => changeOpenEditors(-1);
  }, []);

  return (
    <Box sx={{ display: 'flex', gap: '10px' }}>
      <Button
        size="small"
        variant="outlined"
        onClick={onCancel}
        disabled={isSaving}
        sx={sectionOutlinedCancelButtonSx}
      >
        Cancel
      </Button>
      <Button
        size="small"
        variant="contained"
        onClick={onSave}
        disabled={saveDisabled || isSaving}
        startIcon={
          isSaving ? <CircularProgress size={14} color="inherit" /> : undefined
        }
        sx={sectionContainedButtonSx}
      >
        {isSaving ? 'Saving…' : 'Save'}
      </Button>
    </Box>
  );
}
