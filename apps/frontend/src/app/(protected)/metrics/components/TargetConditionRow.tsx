'use client';

import * as React from 'react';
import Autocomplete from '@mui/material/Autocomplete';
import Box from '@mui/material/Box';
import IconButton from '@mui/material/IconButton';
import MenuItem from '@mui/material/MenuItem';
import TextField from '@mui/material/TextField';
import Typography from '@mui/material/Typography';
import CloseIcon from '@mui/icons-material/Close';
import type { SxProps, Theme } from '@mui/material/styles';
import type {
  ConditionOperatorChoice,
  SpecialFieldChoice,
} from '@/utils/api-client/interfaces/metric';
import {
  type ConditionDraft,
  type FieldOption,
  fieldLabel,
  findOperator,
  operatorLabel,
  SPECIAL_FIELDS_GROUP,
  VALUE_TYPE,
  valueForOperator,
} from '@/utils/metric-target-draft';

/**
 * One grid for every condition row and its headings, so the columns line up
 * whatever is typed. The last column is the remove button's, kept even where
 * there is none so a single field on the grid keeps the same widths. Below `md`
 * a row stacks: the field, then the operator and value side by side.
 */
export const conditionGridColumns = (theme: Theme) => ({
  xs: `minmax(0, 2fr) minmax(0, 3fr) ${theme.spacing(4)}`,
  md: `minmax(0, 5fr) minmax(0, 3fr) minmax(0, 5fr) ${theme.spacing(4)}`,
});

/** Puts a lone field (such as "Which one?") in the grid's Field column. */
export const FIELD_COLUMN_SX: SxProps<Theme> = [
  {
    display: 'grid',
    columnGap: 1,
    '& > *': { gridColumn: { xs: '1 / -1', md: '1 / 2' } },
  },
  theme => ({ gridTemplateColumns: conditionGridColumns(theme) }),
];

const codeInputSx: SxProps<Theme> = {
  '& input': { fontFamily: theme => theme.typography.fontFamilyCode },
};

/** The column headings, said once above the rows instead of in every input. */
export function ConditionGridHeader() {
  return (
    <Box
      aria-hidden
      sx={[
        { display: { xs: 'none', md: 'grid' }, columnGap: 1 },
        theme => ({ gridTemplateColumns: conditionGridColumns(theme) }),
      ]}
    >
      {['Field', 'Operator', 'Value'].map(heading => (
        <Typography key={heading} variant="caption" color="text.secondary">
          {heading}
        </Typography>
      ))}
    </Box>
  );
}

interface TargetConditionRowProps {
  /** 1-based, for the inputs' accessible names. */
  index: number;
  condition: ConditionDraft;
  operators: ConditionOperatorChoice[];
  specialFields: SpecialFieldChoice[];
  fieldOptions: FieldOption[];
  /** Values to suggest for the row's field. */
  suggestions: string[];
  onChange: (condition: ConditionDraft) => void;
  onRemove: () => void;
  /** The remove button, so focus can land on it after another row goes. */
  removeButtonRef?: React.Ref<HTMLButtonElement>;
  /** Mark incomplete parts as errors (after a save attempt). */
  showErrors?: boolean;
  /** The API's refusal of this row, such as a pattern that doesn't work everywhere. */
  apiError?: string | null;
}

/**
 * One condition on the shared grid: the field (special fields and the
 * catalogue's attribute keys, grouped by kind; any key can be typed), the
 * operator, and a value input that fits the operator. Each input is named for
 * screen readers ("Condition 2 field"); the visible names are the headings.
 */
export default function TargetConditionRow({
  index,
  condition,
  operators,
  specialFields,
  fieldOptions,
  suggestions,
  onChange,
  onRemove,
  removeButtonRef,
  showErrors = false,
  apiError = null,
}: TargetConditionRowProps) {
  const id = React.useId();
  const errorId = `${id}-error`;
  const operator = findOperator(condition.op, operators);
  const valueType = operator?.value_type ?? VALUE_TYPE.TEXT;
  const isSpecial = specialFields.some(f => f.field === condition.field);
  const selectedField =
    fieldOptions.find(o => o.field === condition.field) ?? null;
  const name = (part: string) => `Condition ${index} ${part}`;
  const described = apiError ? { 'aria-describedby': errorId } : {};

  const setValue = (value: string | string[]) =>
    onChange({ ...condition, value });

  const valueInput = () => {
    if (!operator?.takes_value) {
      return (
        <Typography variant="body2" color="text.secondary">
          No value
        </Typography>
      );
    }
    const missing =
      !!apiError ||
      (showErrors &&
        (Array.isArray(condition.value)
          ? condition.value.length === 0
          : !condition.value.trim()));
    if (valueType === VALUE_TYPE.LIST) {
      // Each value input is keyed by its type: one Autocomplete reused for the
      // other would keep the list's undefined inputValue and crash.
      return (
        <Autocomplete
          key={VALUE_TYPE.LIST}
          multiple
          freeSolo
          size="small"
          limitTags={2}
          options={suggestions}
          value={Array.isArray(condition.value) ? condition.value : []}
          onChange={(_e, values) => setValue(values.map(String))}
          renderInput={params => (
            <TextField
              {...params}
              placeholder="Type and press Enter"
              error={missing}
              sx={codeInputSx}
              slotProps={{
                htmlInput: {
                  ...params.inputProps,
                  'aria-label': name('values'),
                  'aria-invalid': missing,
                  ...described,
                },
              }}
            />
          )}
        />
      );
    }
    if (valueType === VALUE_TYPE.TEXT) {
      return (
        <Autocomplete
          key={VALUE_TYPE.TEXT}
          freeSolo
          size="small"
          options={suggestions}
          inputValue={Array.isArray(condition.value) ? '' : condition.value}
          onInputChange={(_e, value) => setValue(value)}
          renderInput={params => (
            <TextField
              {...params}
              error={missing}
              sx={codeInputSx}
              slotProps={{
                htmlInput: {
                  ...params.inputProps,
                  'aria-label': name('value'),
                  'aria-invalid': missing,
                  ...described,
                },
              }}
            />
          )}
        />
      );
    }
    const isNumber = valueType === VALUE_TYPE.NUMBER;
    return (
      <TextField
        key={valueType}
        size="small"
        fullWidth
        value={Array.isArray(condition.value) ? '' : condition.value}
        onChange={e => setValue(e.target.value)}
        error={missing}
        sx={codeInputSx}
        slotProps={{
          htmlInput: {
            inputMode: isNumber ? 'decimal' : undefined,
            'aria-label': name(isNumber ? 'number' : 'pattern'),
            ...described,
          },
        }}
      />
    );
  };

  return (
    <Box
      role="group"
      aria-label={`Condition ${index}`}
      data-testid="target-condition-row"
      sx={[
        { display: 'grid', columnGap: 1, rowGap: 1, alignItems: 'center' },
        theme => ({ gridTemplateColumns: conditionGridColumns(theme) }),
      ]}
    >
      <Box sx={{ gridColumn: { xs: '1 / 3', md: 'auto' }, minWidth: 0 }}>
        <Autocomplete<FieldOption, false, false, true>
          freeSolo
          size="small"
          options={fieldOptions}
          groupBy={option => option.group}
          getOptionKey={option =>
            typeof option === 'string' ? option : option.key
          }
          getOptionLabel={option =>
            typeof option === 'string' ? option : option.label
          }
          isOptionEqualToValue={(option, value) => option.field === value.field}
          value={selectedField}
          inputValue={fieldLabel(condition.field, specialFields)}
          onChange={(_e, option) => {
            const field =
              option === null
                ? ''
                : typeof option === 'string'
                  ? option
                  : option.field;
            onChange({ ...condition, field });
          }}
          onInputChange={(_e, text, reason) => {
            // A pick sets the field in onChange; only typing sets it here.
            if (reason === 'input') onChange({ ...condition, field: text });
          }}
          // Keys are long: the list is wider than the field it opens from.
          slotProps={{
            popper: {
              placement: 'bottom-start',
              sx: theme => ({
                [theme.breakpoints.up('sm')]: { minWidth: theme.spacing(60) },
              }),
            },
          }}
          renderOption={(props, option) => {
            const { key, ...rest } = props;
            return (
              <Box
                component="li"
                key={key}
                {...rest}
                sx={{ display: 'flex', gap: 2, alignItems: 'baseline' }}
              >
                <Typography
                  variant="body2"
                  sx={{
                    flex: 1,
                    minWidth: 0,
                    fontFamily: theme =>
                      option.group === SPECIAL_FIELDS_GROUP
                        ? undefined
                        : theme.typography.fontFamilyCode,
                    overflowWrap: 'anywhere',
                  }}
                >
                  {option.label}
                </Typography>
                {option.hint && (
                  <Typography
                    variant="caption"
                    color="text.secondary"
                    sx={{ flexShrink: 0, maxWidth: '45%', textAlign: 'right' }}
                  >
                    {option.hint}
                  </Typography>
                )}
              </Box>
            );
          }}
          renderInput={params => (
            <TextField
              {...params}
              placeholder="Search attributes"
              error={showErrors && !condition.field.trim()}
              sx={isSpecial ? undefined : codeInputSx}
              slotProps={{
                htmlInput: {
                  ...params.inputProps,
                  'aria-label': name('field'),
                  ...described,
                },
              }}
            />
          )}
        />
      </Box>
      <TextField
        select
        size="small"
        value={operator ? condition.op : ''}
        error={showErrors && !operator}
        onChange={e => {
          const next = findOperator(e.target.value, operators);
          onChange({
            ...condition,
            op: e.target.value,
            value: valueForOperator(condition.value, next),
          });
        }}
        slotProps={{
          select: {
            inputProps: { 'aria-label': name('operator'), ...described },
          },
        }}
        sx={{ gridRow: { xs: 2, md: 'auto' }, minWidth: 0 }}
      >
        {operators.map(o => (
          <MenuItem key={o.op} value={o.op}>
            {operatorLabel(o.op)}
          </MenuItem>
        ))}
      </TextField>
      <Box
        sx={{
          gridRow: { xs: 2, md: 'auto' },
          gridColumn: { xs: '2 / 4', md: 'auto' },
          display: 'flex',
          alignItems: 'center',
          minWidth: 0,
          '& > *': { flex: 1, minWidth: 0 },
        }}
      >
        {valueInput()}
      </Box>
      <IconButton
        ref={removeButtonRef}
        aria-label={`Remove condition ${index}`}
        onClick={onRemove}
        size="small"
        sx={{
          gridRow: { xs: 1, md: 'auto' },
          gridColumn: { xs: 3, md: 'auto' },
          justifySelf: 'center',
          color: 'primary.main',
          '&:hover': { color: 'primary.dark' },
        }}
      >
        <CloseIcon fontSize="small" />
      </IconButton>
      {apiError && (
        <Typography
          id={errorId}
          variant="caption"
          color="error.main"
          role="alert"
          data-testid="target-condition-error"
          sx={{ gridColumn: '1 / -1' }}
        >
          {apiError}
        </Typography>
      )}
    </Box>
  );
}
