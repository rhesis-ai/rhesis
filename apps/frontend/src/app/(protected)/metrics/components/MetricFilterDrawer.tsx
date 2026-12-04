'use client';

import * as React from 'react';
import { Box, FormControl, InputLabel, MenuItem, Select } from '@mui/material';
import {
  FilterDrawerShell,
  FilterSection,
  filterChipSx,
  useFilterDrawerDraft,
} from '@/components/common/FilterDrawer';
import { BORDER_RADIUS } from '@/styles/theme';
import {
  METRIC_TYPE_LABELS,
  type MetricTypeValue,
} from '@/constants/metric-types';
import { rem } from '@/styles/theme-constants';
import NextLink from 'next/link';
import Link from '@mui/material/Link';
import Typography from '@mui/material/Typography';
import BookmarkBorderIcon from '@mui/icons-material/BookmarkBorder';
import type { SavedTarget } from '@/utils/api-client/interfaces/saved-target';
import TargetSummaryText from '@/app/(protected)/metrics/components/TargetSummaryText';
import {
  metricCount,
  savedTargetHref,
} from '@/app/(protected)/metrics/components/SavedTargetParts';

export interface MetricDrawerFilters {
  type: string[];
  scoreType: string[];
  target: string[];
  savedTarget: string[];
  requirement: string;
}

export const EMPTY_METRIC_DRAWER_FILTERS: MetricDrawerFilters = {
  type: [],
  scoreType: [],
  target: [],
  savedTarget: [],
  requirement: '',
};

export function hasActiveMetricDrawerFilters(f: MetricDrawerFilters): boolean {
  return (
    f.type.length > 0 ||
    f.scoreType.length > 0 ||
    f.target.length > 0 ||
    f.savedTarget.length > 0 ||
    f.requirement !== ''
  );
}

export function countActiveMetricDrawerFilters(f: MetricDrawerFilters): number {
  return (
    f.type.length +
    f.scoreType.length +
    f.target.length +
    f.savedTarget.length +
    (f.requirement !== '' ? 1 : 0)
  );
}

export interface MetricFilterOptions {
  type: { type_value: string; description: string }[];
  scoreType: { value: string; label: string }[];
  target: { value: string; label: string }[];
  savedTarget: SavedTarget[];
  requirement: { id: string; name: string }[];
}

const selectSx = {
  borderRadius: BORDER_RADIUS.sm,
  fontSize: rem(14),
  '& .MuiOutlinedInput-notchedOutline': {
    borderRadius: BORDER_RADIUS.sm,
  },
};

interface MetricFilterDrawerProps {
  open: boolean;
  onClose: () => void;
  filters: MetricDrawerFilters;
  filterOptions: MetricFilterOptions;
  onApply: (filters: MetricDrawerFilters) => void;
}

export default function MetricFilterDrawer({
  open,
  onClose,
  filters,
  filterOptions,
  onApply,
}: MetricFilterDrawerProps) {
  const { draft, setDraft, handleReset, handleApply } = useFilterDrawerDraft(
    open,
    filters,
    EMPTY_METRIC_DRAWER_FILTERS,
    onApply,
    onClose
  );

  const toggleMulti = (
    key: keyof Pick<
      MetricDrawerFilters,
      'type' | 'scoreType' | 'target' | 'savedTarget'
    >,
    value: string
  ) => {
    setDraft(prev => {
      const arr = prev[key];
      return {
        ...prev,
        [key]: arr.includes(value)
          ? arr.filter(v => v !== value)
          : [...arr, value],
      };
    });
  };

  return (
    <FilterDrawerShell
      open={open}
      onClose={onClose}
      onReset={handleReset}
      onApply={handleApply}
    >
      {filterOptions.type.length > 0 && (
        <FilterSection title="Type">
          <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
            {filterOptions.type.map(opt => (
              <Box
                key={opt.type_value}
                component="button"
                onClick={() => toggleMulti('type', opt.type_value)}
                sx={filterChipSx(draft.type.includes(opt.type_value))}
              >
                {METRIC_TYPE_LABELS[opt.type_value as MetricTypeValue] ??
                  opt.type_value}
              </Box>
            ))}
          </Box>
        </FilterSection>
      )}

      {filterOptions.scoreType.length > 0 && (
        <FilterSection title="Score Type">
          <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
            {filterOptions.scoreType.map(opt => (
              <Box
                key={opt.value}
                component="button"
                onClick={() => toggleMulti('scoreType', opt.value)}
                sx={filterChipSx(draft.scoreType.includes(opt.value))}
              >
                {opt.label}
              </Box>
            ))}
          </Box>
        </FilterSection>
      )}

      {filterOptions.target.length > 0 && (
        <FilterSection title="Target">
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
            {filterOptions.savedTarget.length > 0 && (
              <Typography
                id="metric-filter-builtin"
                variant="overline"
                component="p"
                color="text.secondary"
                sx={{ lineHeight: 1 }}
              >
                Built in
              </Typography>
            )}
            <Box
              role="group"
              aria-labelledby={
                filterOptions.savedTarget.length > 0
                  ? 'metric-filter-builtin'
                  : undefined
              }
              sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}
            >
              {filterOptions.target.map(opt => (
                <Box
                  key={opt.value}
                  component="button"
                  aria-pressed={draft.target.includes(opt.value)}
                  onClick={() => toggleMulti('target', opt.value)}
                  sx={filterChipSx(draft.target.includes(opt.value))}
                >
                  {opt.label}
                </Box>
              ))}
            </Box>
            {filterOptions.savedTarget.length > 0 && (
              <>
                <Typography
                  id="metric-filter-saved"
                  variant="overline"
                  component="p"
                  color="text.secondary"
                  sx={{ lineHeight: 1, mt: 1.5 }}
                >
                  Your targets
                </Typography>
                <Box
                  role="group"
                  aria-labelledby="metric-filter-saved"
                  sx={{
                    display: 'flex',
                    gap: 1,
                    flexWrap: 'wrap',
                    // A long name is cut, not pushed past the drawer's edge.
                    '& > button': { maxWidth: '100%' },
                  }}
                  data-testid="metric-filter-saved-targets"
                >
                  {filterOptions.savedTarget.map(t => {
                    const active = draft.savedTarget.includes(String(t.id));
                    return (
                      <Box
                        key={t.id}
                        component="button"
                        aria-pressed={active}
                        onClick={() => toggleMulti('savedTarget', String(t.id))}
                        title={t.name}
                        sx={filterChipSx(active)}
                      >
                        <Box
                          component="span"
                          sx={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: 0.5,
                            minWidth: 0,
                            maxWidth: '100%',
                            '& svg': { fontSize: rem(16), flexShrink: 0 },
                          }}
                        >
                          <BookmarkBorderIcon aria-hidden />
                          <Box
                            component="span"
                            sx={{
                              overflow: 'hidden',
                              textOverflow: 'ellipsis',
                              whiteSpace: 'nowrap',
                            }}
                          >
                            {t.name}
                          </Box>
                        </Box>
                      </Box>
                    );
                  })}
                </Box>
                {filterOptions.savedTarget
                  .filter(t => draft.savedTarget.includes(String(t.id)))
                  .map(t => (
                    <Box
                      key={t.id}
                      data-testid="filter-saved-target-summary"
                      sx={{
                        p: 2,
                        bgcolor: 'action.hover',
                        borderRadius: BORDER_RADIUS.sm,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 0.5,
                      }}
                    >
                      <Typography variant="body2" sx={{ fontWeight: 'medium' }}>
                        {t.name}
                      </Typography>
                      {t.target_summary && (
                        <Typography variant="body2">
                          Judges{' '}
                          <TargetSummaryText summary={t.target_summary} />.
                        </Typography>
                      )}
                      <Typography variant="caption" color="text.secondary">
                        {t.metric_count
                          ? `Used by ${metricCount(t.metric_count)}`
                          : 'Not used yet'}{' '}
                        ·{' '}
                        <Link
                          component={NextLink}
                          href={savedTargetHref(String(t.id))}
                          aria-label={`Open target ${t.name}`}
                        >
                          Open target
                        </Link>
                      </Typography>
                    </Box>
                  ))}
              </>
            )}
          </Box>
        </FilterSection>
      )}

      {filterOptions.requirement.length > 0 && (
        <FilterSection title="Requirement">
          <FormControl fullWidth size="small">
            <InputLabel id="metric-filter-requirement-label">
              Requirement
            </InputLabel>
            <Select
              labelId="metric-filter-requirement-label"
              value={draft.requirement}
              label="Requirement"
              onChange={e =>
                setDraft(prev => ({ ...prev, requirement: e.target.value }))
              }
              sx={selectSx}
            >
              <MenuItem value="">All requirements</MenuItem>
              {filterOptions.requirement.map(opt => (
                <MenuItem key={opt.id} value={opt.name}>
                  {opt.name}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
        </FilterSection>
      )}
    </FilterDrawerShell>
  );
}
