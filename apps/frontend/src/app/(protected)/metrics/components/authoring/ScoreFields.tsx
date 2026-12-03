'use client';

import * as React from 'react';
import Box from '@mui/material/Box';
import Chip from '@mui/material/Chip';
import FormControl from '@mui/material/FormControl';
import InputLabel from '@mui/material/InputLabel';
import MenuItem from '@mui/material/MenuItem';
import Select from '@mui/material/Select';
import TextField from '@mui/material/TextField';
import Typography from '@mui/material/Typography';
import CheckIcon from '@mui/icons-material/Check';
import BaseTag from '@/components/common/BaseTag';
import {
  SCORE_TYPE_LABELS,
  SCORE_TYPES,
  THRESHOLD_OPERATORS,
  type ScoreTypeValue,
} from '@/constants/score-types';
import type { ThresholdOperator } from '@/utils/api-client/interfaces/metric';
import type { MetricForm } from '@/utils/metric-form';
import { validateScore } from '@/utils/validation';

export type ScoreFieldValues = Pick<
  MetricForm,
  | 'score_type'
  | 'categories'
  | 'passing_categories'
  | 'min_score'
  | 'max_score'
  | 'threshold'
  | 'threshold_operator'
>;

function RequiredMark() {
  return (
    <Typography component="span" sx={{ color: 'error.main' }}>
      *
    </Typography>
  );
}

interface ScoreFieldsProps {
  value: ScoreFieldValues;
  onChange: (patch: Partial<ScoreFieldValues>) => void;
  /** Picking a score type; defaults to setting it. */
  onScoreTypeChange?: (scoreType: ScoreTypeValue) => void;
  showErrors?: boolean;
  /** Shown under the score type, such as why the model holds it. */
  scoreTypeNotice?: React.ReactNode;
}

/** How a judge scores: numeric with a range and a pass threshold, or categories. */
export default function ScoreFields({
  value,
  onChange,
  onScoreTypeChange,
  showErrors = false,
  scoreTypeNotice,
}: ScoreFieldsProps) {
  const operatorId = React.useId();
  const scoreError = (text: string, label: string) =>
    showErrors ? validateScore(text, label).message : undefined;
  const minError = scoreError(value.min_score, 'Minimum Score');
  const maxError = scoreError(value.max_score, 'Maximum Score');
  const thresholdError = scoreError(value.threshold, 'Threshold Value');
  const categoriesShort = value.categories.length < 2;
  const noPassing = value.passing_categories.length < 1;

  return (
    <>
      <Box sx={{ mb: 3 }}>
        <Typography variant="body1" sx={{ mb: 1, fontWeight: 'medium' }}>
          Score Type <RequiredMark />
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Choose how this metric will be scored:
        </Typography>
        <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
          {([SCORE_TYPES.NUMERIC, SCORE_TYPES.CATEGORICAL] as const).map(
            scoreType => {
              const isSelected = value.score_type === scoreType;
              return (
                <Chip
                  key={scoreType}
                  label={SCORE_TYPE_LABELS[scoreType]}
                  clickable
                  aria-pressed={isSelected}
                  color={isSelected ? 'primary' : 'default'}
                  variant={isSelected ? 'filled' : 'outlined'}
                  onClick={() =>
                    onScoreTypeChange
                      ? onScoreTypeChange(scoreType)
                      : onChange({ score_type: scoreType })
                  }
                  sx={{
                    '&:hover': {
                      backgroundColor: isSelected
                        ? 'primary.dark'
                        : 'action.hover',
                    },
                  }}
                />
              );
            }
          )}
        </Box>
        {scoreTypeNotice}
      </Box>

      {value.score_type === SCORE_TYPES.CATEGORICAL && (
        <>
          <Box sx={{ mb: 3 }}>
            <Typography variant="body1" sx={{ mb: 1, fontWeight: 'medium' }}>
              Categories <RequiredMark />
            </Typography>
            <Typography
              variant="body2"
              color={showErrors && categoriesShort ? 'error' : 'text.secondary'}
              sx={{ mb: 2 }}
            >
              {showErrors && categoriesShort
                ? 'At least 2 categories are required'
                : 'Define the possible categorical values the LLM can return (minimum 2 required)'}
            </Typography>
            <BaseTag
              value={value.categories}
              onChange={categories =>
                onChange({
                  categories,
                  // A passing category that was removed can't pass any more.
                  passing_categories: value.passing_categories.filter(pc =>
                    categories.includes(pc)
                  ),
                })
              }
              label="Categories"
              placeholder="Add category (e.g., Excellent, Good, Poor)"
              helperText="Press Enter or comma to add each category"
              chipColor="primary"
              addOnBlur
              delimiters={[',', 'Enter']}
              size="small"
            />
          </Box>

          {value.categories.length >= 2 && (
            <Box sx={{ mb: 3 }}>
              <Typography variant="body1" sx={{ mb: 1, fontWeight: 'medium' }}>
                Passing Categories <RequiredMark />
              </Typography>
              <Typography
                variant="body2"
                color={showErrors && noPassing ? 'error' : 'text.secondary'}
                sx={{ mb: 2 }}
              >
                {showErrors && noPassing
                  ? 'At least one passing category must be selected'
                  : 'Select which categories indicate a successful/passing result (at least one required)'}
              </Typography>
              <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
                {value.categories.map(category => {
                  const isSelected =
                    value.passing_categories.includes(category);
                  return (
                    <Chip
                      key={category}
                      label={category}
                      clickable
                      aria-pressed={isSelected}
                      color={isSelected ? 'success' : 'default'}
                      variant={isSelected ? 'filled' : 'outlined'}
                      onClick={() =>
                        onChange({
                          passing_categories: isSelected
                            ? value.passing_categories.filter(
                                c => c !== category
                              )
                            : [...value.passing_categories, category],
                        })
                      }
                      icon={isSelected ? <CheckIcon /> : undefined}
                      sx={{
                        '&:hover': {
                          backgroundColor: isSelected
                            ? 'success.dark'
                            : 'action.hover',
                        },
                      }}
                    />
                  );
                })}
              </Box>
            </Box>
          )}
        </>
      )}

      {value.score_type === SCORE_TYPES.NUMERIC && (
        <>
          <Box sx={{ display: 'flex', gap: 2, mb: 3 }}>
            <TextField
              required
              type="number"
              label="Minimum Score"
              value={value.min_score}
              onChange={e => onChange({ min_score: e.target.value })}
              error={minError !== undefined}
              helperText={minError}
              fullWidth
            />
            <TextField
              required
              type="number"
              label="Maximum Score"
              value={value.max_score}
              onChange={e => onChange({ max_score: e.target.value })}
              error={maxError !== undefined}
              helperText={maxError}
              fullWidth
            />
          </Box>

          <Box sx={{ mb: 3 }}>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              Define the threshold condition for passing:
            </Typography>
            <Box sx={{ display: 'flex', gap: 2 }}>
              <TextField
                required
                type="number"
                label="Threshold Value"
                value={value.threshold}
                onChange={e => onChange({ threshold: e.target.value })}
                error={thresholdError !== undefined}
                helperText={thresholdError}
                fullWidth
              />
              <FormControl fullWidth>
                <InputLabel id={operatorId} required>
                  Operator
                </InputLabel>
                <Select
                  labelId={operatorId}
                  value={value.threshold_operator}
                  label="Operator"
                  onChange={e =>
                    onChange({
                      threshold_operator: e.target.value as ThresholdOperator,
                    })
                  }
                >
                  {THRESHOLD_OPERATORS.map(operator => (
                    <MenuItem key={operator} value={operator}>
                      {operator}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Box>
          </Box>
        </>
      )}
    </>
  );
}
