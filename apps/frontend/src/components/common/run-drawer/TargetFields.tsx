'use client';

import React from 'react';
import {
  Autocomplete,
  Box,
  Chip,
  FormControl,
  FormHelperText,
  TextField,
} from '@mui/material';
import type { UUID } from 'crypto';
import { drawerDisabledFieldSx } from '@/components/common/drawerFormFieldSx';
import type { Endpoint } from '@/utils/api-client/interfaces/endpoint';
import type { TestSet } from '@/utils/api-client/interfaces/test-set';
import { plural } from './run-drawer-format';

export interface EndpointOption {
  id: UUID;
  name: string;
  environment?: Endpoint['environment'];
  project_id?: string;
  organization_id?: string;
  connection_type?: string;
}

/** A value the current mode doesn't let you change, shown as a disabled field. */
export function FixedField({ label, value }: { label: string; value: string }) {
  return (
    <TextField
      label={label}
      value={value}
      disabled
      fullWidth
      InputLabelProps={{ shrink: true }}
      sx={drawerDisabledFieldSx}
    />
  );
}

const ENVIRONMENT_COLOR = {
  production: 'error',
  staging: 'warning',
  development: 'success',
  local: 'success',
} as const;

export function EndpointField({
  endpoints,
  value,
  onChange,
  loading,
}: {
  endpoints: EndpointOption[];
  value: UUID | null;
  onChange: (id: UUID | null) => void;
  loading: boolean;
}) {
  return (
    <FormControl fullWidth>
      <Autocomplete
        options={endpoints}
        value={endpoints.find(e => e.id === value) || null}
        onChange={(_, v) => onChange(v?.id ?? null)}
        getOptionLabel={opt => opt.name}
        renderInput={params => (
          <TextField
            {...params}
            label="Endpoint"
            required
            placeholder="Select endpoint"
          />
        )}
        renderOption={(props, option) => {
          const { key: _key, ...otherProps } = props;
          return (
            <Box
              key={option.id}
              {...otherProps}
              component="li"
              sx={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
              }}
            >
              <span>{option.name}</span>
              {option.environment && (
                <Chip
                  label={option.environment}
                  size="small"
                  color={
                    option.environment.startsWith('local-')
                      ? ENVIRONMENT_COLOR.local
                      : ENVIRONMENT_COLOR[
                          option.environment as keyof typeof ENVIRONMENT_COLOR
                        ]
                  }
                  sx={{ ml: 1 }}
                />
              )}
            </Box>
          );
        }}
        isOptionEqualToValue={(a, b) => a.id === b.id}
      />
      {endpoints.length === 0 && !loading && (
        <FormHelperText>No endpoints available for this project</FormHelperText>
      )}
    </FormControl>
  );
}

const testSetLabel = (testSet: TestSet) => testSet.name || 'Unnamed Test Set';

/** Several test sets, run together as one batch: one test run each.
 *
 * The chips are the batch, so removing one here is how a caller drops a set the
 * list picked. Over the server's ceiling the field says so rather than letting
 * the run be refused after the fact.
 */
export function TestSetsField({
  testSets,
  value,
  onChange,
  maxSets,
  loading = false,
}: {
  testSets: TestSet[];
  value: TestSet[];
  onChange: (testSets: TestSet[]) => void;
  /** The most runs one batch may start. */
  maxSets: number;
  loading?: boolean;
}) {
  const overCeiling = value.length > maxSets;
  const helperText = loading
    ? 'Loading the chosen test sets…'
    : overCeiling
      ? `A batch runs at most ${maxSets} test sets. Remove ${value.length - maxSets}.`
      : value.length === 0
        ? 'Each test set becomes its own test run, all started together.'
        : `${plural(value.length, 'test set')}, so ${plural(value.length, 'test run')}.`;

  return (
    <Autocomplete
      multiple
      disableCloseOnSelect
      // A picked set drops out of the list, so what is left is what can still be added.
      filterSelectedOptions
      options={testSets}
      value={value}
      onChange={(_, next) => onChange(next)}
      getOptionLabel={testSetLabel}
      isOptionEqualToValue={(a, b) => a.id === b.id}
      renderOption={(props, option) => {
        const { key: _key, ...otherProps } = props;
        return (
          <Box component="li" key={option.id} {...otherProps}>
            {testSetLabel(option)}
          </Box>
        );
      }}
      renderValue={(selected, getItemProps) =>
        selected.map((option, index) => {
          const { key: _key, ...chipProps } = getItemProps({ index });
          return (
            <Chip
              key={option.id}
              label={testSetLabel(option)}
              size="small"
              {...chipProps}
            />
          );
        })
      }
      fullWidth
      renderInput={params => (
        <TextField
          {...params}
          label="Test sets"
          required
          placeholder={value.length === 0 ? 'Search test sets' : undefined}
          error={overCeiling}
          helperText={helperText}
        />
      )}
    />
  );
}

export function TestSetField({
  testSets,
  value,
  onChange,
}: {
  testSets: TestSet[];
  value: TestSet | null;
  onChange: (testSet: TestSet | null) => void;
}) {
  return (
    <Autocomplete
      options={testSets}
      value={value}
      onChange={(_, v) => onChange(v)}
      getOptionLabel={testSetLabel}
      isOptionEqualToValue={(a, b) => a.id === b.id}
      renderOption={(props, option) => {
        const { key: _key, ...otherProps } = props;
        return (
          <Box component="li" key={option.id} {...otherProps}>
            {testSetLabel(option)}
          </Box>
        );
      }}
      fullWidth
      renderInput={params => (
        <TextField {...params} label="Test Set" required />
      )}
    />
  );
}
