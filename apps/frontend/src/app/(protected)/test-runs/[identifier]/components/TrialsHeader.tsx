'use client';

import React from 'react';
import { Box, ButtonBase, IconButton, Typography } from '@mui/material';
import ChevronLeftIcon from '@mui/icons-material/ChevronLeft';
import ChevronRightIcon from '@mui/icons-material/ChevronRight';
import PersonIcon from '@mui/icons-material/Person';
import { useTrialsToolCalls } from '@/hooks/useExpectedToolCalls';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import {
  getTestResultLabel,
  hasConflictingAnnotation,
} from '@/utils/test-result-status';
import { BORDER_RADIUS } from '@/styles/theme-constants';
import { resultHasAnyHumanAnnotation } from './result-annotations';
import { traceOfResult } from './result-trace';
import { countPassed, isMixed } from './trials';
import { metricFacts, toolFacts } from './trials-facts';
import TrialMark from './TrialMark';

interface TrialsHeaderProps {
  /** Every trial of the test, in order. */
  trials: TestResultDetail[];
  shown: TestResultDetail;
  onShowTrial: (result: TestResultDetail) => void;
  question?: string;
  projectId?: string;
  /** Whether the drawer is open, so that a closed one asks for nothing. */
  active: boolean;
}

/** Above the drawer's tabs: how the trials went, and the way from one to the next. */
export default function TrialsHeader({
  trials,
  shown,
  onShowTrial,
  question,
  projectId,
  active,
}: TrialsHeaderProps) {
  const index = trials.findIndex(one => one.id === shown.id);
  const toolCalls = useTrialsToolCalls(
    trials.map(one => traceOfResult(one, projectId)),
    active
  );
  const facts = [
    ...metricFacts(trials, shown),
    ...(toolCalls ? toolFacts(toolCalls, index) : []),
  ];

  // Without this, a metric that failed beside a trial that passed reads as a contradiction.
  const notes = trials.flatMap((one, position) =>
    hasConflictingAnnotation(one)
      ? [
          `A person changed trial ${position + 1} to ${getTestResultLabel(one).toLowerCase()}.`,
        ]
      : []
  );
  if (isMixed(trials)) notes.push('One failed trial fails the test.');

  const arrow = (label: string, to: number, Icon: typeof ChevronLeftIcon) => (
    <IconButton
      size="small"
      aria-label={label}
      // Not `disabled`, which would drop the focus of whoever just reached the end.
      aria-disabled={!trials[to]}
      disableRipple={!trials[to]}
      onClick={() => trials[to] && onShowTrial(trials[to])}
      sx={{
        border: 1,
        borderColor: 'currentcolor',
        borderRadius: BORDER_RADIUS.sm,
        color: 'primary.main',
        '&[aria-disabled="true"]': {
          color: 'action.disabled',
          cursor: 'default',
          bgcolor: 'transparent',
        },
      }}
    >
      <Icon fontSize="small" />
    </IconButton>
  );

  return (
    <Box
      component="section"
      aria-label="Trials"
      sx={{
        flexShrink: 0,
        pb: 2,
        mb: 2,
        borderBottom: 1,
        borderColor: 'divider',
      }}
    >
      <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 3, mb: 1 }}>
        <Typography
          variant="h6"
          component="h2"
          sx={{
            flex: 1,
            minWidth: 0,
            overflowWrap: 'anywhere',
            overflow: 'hidden',
            display: '-webkit-box',
            WebkitLineClamp: 2,
            WebkitBoxOrient: 'vertical',
          }}
        >
          {question}
        </Typography>
        <Box
          sx={{ display: 'flex', alignItems: 'center', gap: 1, flexShrink: 0 }}
        >
          {arrow('Previous trial', index - 1, ChevronLeftIcon)}
          <Typography variant="subtitle2" component="span" aria-live="polite">
            {`Trial ${index + 1} of ${trials.length}`}
          </Typography>
          {arrow('Next trial', index + 1, ChevronRightIcon)}
        </Box>
      </Box>

      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: 1.5,
        }}
      >
        <Typography variant="body2">
          {`Passed in ${countPassed(trials)} of ${trials.length} trials`}
        </Typography>
        <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1 }}>
          {trials.map((one, position) => {
            const annotated = resultHasAnyHumanAnnotation(one);
            return (
              <ButtonBase
                key={one.id}
                aria-label={`Trial ${position + 1}, ${getTestResultLabel(one)}${annotated ? ', annotated' : ''}`}
                aria-current={one.id === shown.id ? 'true' : undefined}
                onClick={() => onShowTrial(one)}
                sx={theme => ({
                  borderRadius: BORDER_RADIUS.xs,
                  outlineOffset: theme.spacing(0.25),
                  '&[aria-current]': {
                    outline: `${theme.spacing(0.25)} solid ${theme.palette.text.primary}`,
                  },
                  '&.Mui-focusVisible': {
                    outline: `${theme.spacing(0.25)} solid ${theme.palette.primary.main}`,
                    outlineOffset: theme.spacing(0.5),
                  },
                })}
              >
                <TrialMark result={one} size="medium" />
                {annotated && (
                  <PersonIcon
                    aria-hidden
                    sx={theme => ({
                      position: 'absolute',
                      zIndex: 1,
                      top: theme.spacing(-0.75),
                      right: theme.spacing(-0.75),
                      fontSize: theme.spacing(1.75),
                      borderRadius: '50%',
                      bgcolor: 'background.paper',
                      color: 'text.primary',
                    })}
                  />
                )}
              </ButtonBase>
            );
          })}
        </Box>
        {notes.length > 0 && (
          <Typography variant="body2" color="text.secondary">
            {notes.join(' ')}
          </Typography>
        )}
      </Box>

      {facts.length > 0 && (
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
          {facts.map((fact, position) => (
            // eslint-disable-next-line react/no-array-index-key -- display-only
            <React.Fragment key={position}>
              {position > 0 && ' '}
              {fact.map((piece, place) =>
                typeof piece === 'string' ? (
                  piece
                ) : (
                  <Box
                    // eslint-disable-next-line react/no-array-index-key -- display-only
                    key={place}
                    component="span"
                    sx={{ color: 'text.primary', fontWeight: 600 }}
                  >
                    {piece.name}
                  </Box>
                )
              )}
            </React.Fragment>
          ))}
        </Typography>
      )}
    </Box>
  );
}
