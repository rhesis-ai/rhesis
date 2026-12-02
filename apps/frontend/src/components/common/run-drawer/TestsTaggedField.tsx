'use client';

import React from 'react';
import {
  Autocomplete,
  Box,
  Chip,
  MenuItem,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import type { TestSetTestTag } from '@/utils/api-client/interfaces/test-set';
import { plural } from './run-drawer-format';
import { TAG_MATCH, type TagMatch } from './run-drawer-types';

/** Run only the tests carrying the chosen tags. Empty runs every test. */
export default function TestsTaggedField({
  tags,
  value,
  onChange,
  match,
  onMatchChange,
}: {
  /** The tags on the chosen sets' tests, with how many tests carry each. */
  tags: TestSetTestTag[];
  value: string[];
  onChange: (value: string[]) => void;
  match: TagMatch;
  onMatchChange: (match: TagMatch) => void;
}) {
  const countOf = new Map(tags.map(tag => [tag.name, tag.test_count]));
  // A re-run or schedule can name a tag no test carries any more; keep it visible.
  const options = [
    ...tags.map(tag => tag.name),
    ...value.filter(name => !countOf.has(name)),
  ];

  const field = (
    <Autocomplete
      multiple
      options={options}
      value={value}
      onChange={(_, next) => onChange(next)}
      renderOption={(props, option) => {
        const { key: _key, ...otherProps } = props;
        return (
          <Box
            component="li"
            key={option}
            {...otherProps}
            sx={{ display: 'flex', justifyContent: 'space-between', gap: 2 }}
          >
            <span>{option}</span>
            <Typography variant="body2" color="text.secondary">
              {plural(countOf.get(option) ?? 0, 'test')}
            </Typography>
          </Box>
        );
      }}
      renderValue={(selected, getItemProps) =>
        selected.map((option, index) => {
          const { key, ...itemProps } = getItemProps({ index });
          return <Chip key={key} label={option} size="small" {...itemProps} />;
        })
      }
      fullWidth
      renderInput={params => (
        <TextField
          {...params}
          // "Tags on the tests", not "tags": a test set carries tags of its own,
          // and with a tag chosen above both are on screen at once.
          label="Tags on the tests"
          placeholder={value.length === 0 ? 'All tests' : undefined}
          helperText={
            value.length === 0
              ? 'Leave empty to run every test in these sets.'
              : match === TAG_MATCH.ALL
                ? 'Runs the tests carrying every one of these tags.'
                : 'Runs the tests carrying any of these tags.'
          }
          InputLabelProps={{ shrink: true }}
        />
      )}
    />
  );

  // One tag means the same tests either way, so the choice only appears once it matters.
  if (value.length < 2) return field;

  return (
    <Stack direction="row" spacing={2} alignItems="flex-start">
      <Box sx={{ flex: 1 }}>{field}</Box>
      <TextField
        select
        label="Match"
        value={match}
        onChange={event => onMatchChange(event.target.value as TagMatch)}
        sx={{ minWidth: theme => theme.spacing(14) }}
      >
        <MenuItem value={TAG_MATCH.ANY}>Any tag</MenuItem>
        <MenuItem value={TAG_MATCH.ALL}>All tags</MenuItem>
      </TextField>
    </Stack>
  );
}
