'use client';

import * as React from 'react';
import { Box, Typography } from '@mui/material';
import { FilterSection } from '@/components/common/FilterDrawer';
import { PrimarySegmentedPills } from '@/components/common/GridToolbar';
import type {
  ActivityPresenceFilters,
  PresenceFilterValue,
} from './presence-filter';
import { rem } from '@/styles/theme-constants';

const PRESENCE_OPTIONS = [
  { value: 'all', label: 'All' },
  { value: 'with', label: 'With' },
  { value: 'without', label: 'Without' },
] as const;

interface PresenceFilterRowProps {
  label: string;
  tabs: { value: string; label: string }[];
  activeValue: string;
  onChange: (value: PresenceFilterValue) => void;
}

function PresenceFilterRow({
  label,
  tabs,
  activeValue,
  onChange,
}: PresenceFilterRowProps) {
  return (
    <Box
      sx={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 2,
      }}
    >
      <Typography
        sx={{
          fontSize: rem(14),
          color: theme => theme.palette.greyscale.body,
          flexShrink: 0,
        }}
      >
        {label}
      </Typography>
      {/* The shared segmented control: dividers, a cleanly clipped pill outline
          and keyboard focus, like the status pills elsewhere. Wrapped so it keeps
          its own width at the row's right edge instead of centering in the gap. */}
      <Box sx={{ flexShrink: 0 }}>
        <PrimarySegmentedPills
          mode="single"
          tabs={tabs}
          activeValue={activeValue}
          onSingleChange={value => onChange(value as PresenceFilterValue)}
        />
      </Box>
    </Box>
  );
}

interface ActivityPresenceFiltersSectionProps {
  values: ActivityPresenceFilters;
  onChange: (next: ActivityPresenceFilters) => void;
  showAnnotations?: boolean;
}

export default function ActivityPresenceFiltersSection({
  values,
  onChange,
  showAnnotations = false,
}: ActivityPresenceFiltersSectionProps) {
  const setField = (
    field: keyof ActivityPresenceFilters,
    value: PresenceFilterValue
  ) => {
    onChange({ ...values, [field]: value });
  };

  return (
    <FilterSection title="Activity">
      <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
        <PresenceFilterRow
          label="Tags"
          tabs={[...PRESENCE_OPTIONS]}
          activeValue={values.tags}
          onChange={value => setField('tags', value)}
        />
        {showAnnotations && (
          <PresenceFilterRow
            label="Annotations"
            tabs={[...PRESENCE_OPTIONS]}
            activeValue={values.annotations ?? 'all'}
            onChange={value => setField('annotations', value)}
          />
        )}
        <PresenceFilterRow
          label="Comments"
          tabs={[...PRESENCE_OPTIONS]}
          activeValue={values.comments}
          onChange={value => setField('comments', value)}
        />
        <PresenceFilterRow
          label="Tasks"
          tabs={[...PRESENCE_OPTIONS]}
          activeValue={values.tasks}
          onChange={value => setField('tasks', value)}
        />
      </Box>
    </FilterSection>
  );
}
