import type { Theme } from '@mui/material/styles';
import type { SystemStyleObject } from '@mui/system';
import { BORDER_RADIUS } from '@/styles/theme';
import { rem } from '@/styles/theme-constants';

/**
 * Tertiary button with icon (Figma Frontend, node 1658:21199): primary text, no
 * fill. Hover outlines it in light blue; open (its menu or panel showing) in
 * dark blue. The 1px border is always there, transparent at rest, so the
 * outline doesn't shift the layout.
 */
// A plain style object (not SxProps), so it can sit under a selector too.
export const tertiaryButtonSx: SystemStyleObject<Theme> = {
  px: 2,
  py: 1,
  minWidth: 0,
  fontSize: rem(14),
  lineHeight: rem(20),
  // Bold, like the segmented pills and selection toggle they share toolbars with.
  fontWeight: 700,
  textTransform: 'none',
  color: 'primary.main',
  border: '1px solid transparent',
  borderRadius: BORDER_RADIUS.sm,
  '& .MuiButton-startIcon': { ml: 0, mr: 1 },
  '&:hover': {
    bgcolor: 'transparent',
    borderColor: 'primary.light',
    color: 'primary.light',
  },
  '&[aria-expanded="true"]': {
    borderColor: 'primary.dark',
    color: 'primary.dark',
  },
};
