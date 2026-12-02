'use client';

import React, { useEffect, useState } from 'react';
import { Box, ButtonBase, Collapse, Typography } from '@mui/material';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import { drawerFieldsSx } from '@/components/common/drawerFormFieldSx';
import { BORDER_RADIUS } from '@/styles/theme';
import { formSectionHeadlineSx } from '@/components/common/FormSectionDivider';

interface Props {
  title: string;
  /** One line shown beside the title while the section is folded. */
  summary?: React.ReactNode;
  defaultExpanded?: boolean;
  /** Folds the section when this turns true, e.g. once its field is filled for the user. */
  collapse?: boolean;
  /** Whether the section should be open is not known yet, because what decides it
   * is still loading. Stays folded until it is, rather than opening on a guess and
   * folding itself a moment later. */
  pending?: boolean;
  children: React.ReactNode;
}

/**
 * A run drawer section: a FormSectionDivider-style heading over a divider line,
 * which folds the section down to its title and a one-line summary.
 */
export default function RunDrawerSection({
  title,
  summary,
  defaultExpanded = true,
  collapse = false,
  pending = false,
  children,
}: Props) {
  // `collapse` counts at mount too. Starting from `defaultExpanded` alone meant
  // a section whose field was already filled in opened for one frame and then
  // folded itself, which is the flicker, not the fix for it.
  const [expanded, setExpanded] = useState(
    pending ? false : defaultExpanded && !collapse
  );
  const contentId = React.useId();

  // Fold when `collapse` turns true; unfold again only if that fold was ours
  // (the user may have closed the section themselves).
  const autoCollapsed = React.useRef(!pending && collapse);
  const settled = React.useRef(!pending);
  // What `collapse` was last time this ran. The effect also wakes on `pending`
  // and `defaultExpanded`, and without this a background refetch flipping
  // `pending` would re-apply a fold the reader had already undone by hand.
  const wasCollapse = React.useRef(collapse);
  useEffect(() => {
    if (!settled.current) {
      if (pending) return;
      // First time the answer is known: take it without having shown the guess.
      settled.current = true;
      autoCollapsed.current = collapse;
      wasCollapse.current = collapse;
      setExpanded(defaultExpanded && !collapse);
      return;
    }
    if (collapse === wasCollapse.current) return;
    wasCollapse.current = collapse;
    if (collapse) {
      autoCollapsed.current = true;
      setExpanded(false);
    } else if (autoCollapsed.current) {
      autoCollapsed.current = false;
      setExpanded(true);
    }
  }, [collapse, pending, defaultExpanded]);

  return (
    <Box sx={{ borderBottom: 1, borderColor: 'divider', pb: 2 }}>
      <ButtonBase
        onClick={() => setExpanded(prev => !prev)}
        aria-expanded={expanded}
        aria-controls={contentId}
        sx={{
          width: '100%',
          display: 'flex',
          alignItems: 'center',
          gap: 2,
          py: 1,
          textAlign: 'left',
          borderRadius: BORDER_RADIUS.xs,
        }}
      >
        <Typography
          component="span"
          sx={{ ...formSectionHeadlineSx, flexShrink: 0 }}
        >
          {title}
        </Typography>
        <Typography
          component="span"
          variant="body2"
          color="text.secondary"
          noWrap
          sx={{ flex: 1, textAlign: 'right' }}
        >
          {!expanded && summary}
        </Typography>
        <ExpandMoreIcon
          fontSize="small"
          sx={{
            color: 'text.secondary',
            transform: expanded ? 'rotate(180deg)' : 'none',
            transition: theme => theme.transitions.create('transform'),
          }}
        />
      </ButtonBase>
      {/* Folded fields stay mounted, so their state and pending requests survive. */}
      <Collapse in={expanded} id={contentId}>
        <Box sx={{ pt: 2.5, pb: 1 }}>
          <Box sx={drawerFieldsSx}>{children}</Box>
        </Box>
      </Collapse>
    </Box>
  );
}
