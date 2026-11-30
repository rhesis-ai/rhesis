'use client';

import React, { useEffect, useState } from 'react';
import { Paper } from '@mui/material';
import type { Theme } from '@mui/material/styles';
import BaseTag, { type TaggableEntity } from '@/components/common/BaseTag';
import { drawerTagFieldSx } from '@/components/common/drawerFormFieldSx';
import { EntityType } from '@/utils/api-client/interfaces/tag';
import { BORDER_RADIUS, ELEVATION } from '@/styles/theme';

interface EntityTagsCardProps {
  entityType: EntityType;
  entity: TaggableEntity;
  /** For people who may view but not change the entity. */
  disabled?: boolean;
  /**
   * Called with the names the card shows whenever they change: right away on
   * an edit, before it is saved, and again with the old names if the save fails.
   */
  onChange?: (tagNames: string[]) => void;
  /** Called after a change has been saved. */
  onSaved?: () => void;
}

/**
 * A detail page's tags in a card of their own. Tags are added and removed in
 * place, each change saved as it is made, with no Edit/Save step.
 */
export default function EntityTagsCard({
  entityType,
  entity,
  disabled = false,
  onChange,
  onSaved,
}: EntityTagsCardProps) {
  const [tagNames, setTagNames] = useState<string[]>([]);

  useEffect(() => {
    setTagNames((entity.tags ?? []).map(tag => tag.name));
  }, [entity.tags]);

  return (
    <Paper
      elevation={0}
      sx={{
        p: '30px',
        borderRadius: BORDER_RADIUS.md,
        boxShadow: (theme: Theme) =>
          theme.palette.mode === 'light' ? ELEVATION.xs : 'none',
        bgcolor: (theme: Theme) =>
          theme.palette.mode === 'light'
            ? theme.palette.common.white
            : theme.palette.greyscale.surface1,
        border: (theme: Theme) => `1px solid ${theme.palette.greyscale.border}`,
      }}
    >
      {/* No section heading: the field's own label already says "Tags", and is
          what gives the input its accessible name. */}
      <BaseTag
        value={tagNames}
        onChange={names => {
          setTagNames(names);
          onChange?.(names);
        }}
        label="Tags"
        placeholder="Add tags (press Enter or comma to add)"
        chipColor="default"
        addOnBlur
        delimiters={[',', 'Enter']}
        size="small"
        margin="none"
        fullWidth
        disabled={disabled}
        entityType={entityType}
        entity={entity}
        onTagUpdate={onSaved}
        sx={drawerTagFieldSx}
      />
    </Paper>
  );
}
