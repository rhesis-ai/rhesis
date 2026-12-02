'use client';

import React, { useState } from 'react';
import { Box, ButtonBase, Collapse, Typography } from '@mui/material';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import { BORDER_RADIUS } from '@/styles/theme';

/** A fold inside a section, for a field most runs leave alone: quieter than a
 * section heading, and it stays beside what it narrows. */
export default function RunDrawerSubSection({
  title,
  summary,
  defaultExpanded = false,
  children,
}: {
  title: string;
  summary?: React.ReactNode;
  defaultExpanded?: boolean;
  children: React.ReactNode;
}) {
  const [expanded, setExpanded] = useState(defaultExpanded);
  const contentId = React.useId();

  return (
    <Box>
      <ButtonBase
        onClick={() => setExpanded(prev => !prev)}
        aria-expanded={expanded}
        aria-controls={contentId}
        sx={{
          width: '100%',
          display: 'flex',
          alignItems: 'center',
          gap: 1,
          py: 0.5,
          textAlign: 'left',
          borderRadius: BORDER_RADIUS.xs,
          color: 'primary.main',
        }}
      >
        <ExpandMoreIcon
          fontSize="small"
          sx={{
            transform: expanded ? 'rotate(180deg)' : 'none',
            transition: theme => theme.transitions.create('transform'),
          }}
        />
        <Typography component="span" variant="body2" sx={{ fontWeight: 500 }}>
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
      </ButtonBase>
      <Collapse in={expanded} id={contentId}>
        <Box sx={{ pt: 1.5 }}>{children}</Box>
      </Collapse>
    </Box>
  );
}
