'use client';

import * as React from 'react';
import {
  Box,
  Button,
  Collapse,
  Divider,
  Link,
  Slider,
  Typography,
} from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import PenelopeIcon from '@/components/common/PenelopeIcon';
import { BORDER_RADIUS } from '@/styles/theme-constants';
import {
  DEFAULT_MAX_MESSAGES,
  MAX_GOAL_LENGTH,
  MAX_GUIDANCE_LENGTH,
  MAX_MESSAGES,
  MAX_SCENARIO_LENGTH,
  type Simulation,
} from '@/utils/api-client/interfaces/test-spec';
import type { ConfigDraft } from './config-draft';
import SpecTextField from './SpecTextField';
import { SPEC_COPY } from './strings';

const LIMIT_MARKS = [1, 10, 25, MAX_MESSAGES].map(value => ({
  value,
  label: String(value),
}));
// Penelope's own default when no minimum is set.
const MIN_SHARE_OF_MAX = 0.8;

interface SimulationTabProps {
  draft: ConfigDraft;
  setDraft: (next: ConfigDraft) => void;
  isEditing: boolean;
  showErrors: boolean;
  /** The caller may update the test. */
  editable: boolean;
  /** Opens the card for editing, so "Set up simulation" works from view mode. */
  startEditing: () => void;
}

export function messageLimits(simulation: Simulation): [number, number] {
  const max = simulation.max_messages ?? DEFAULT_MAX_MESSAGES;
  const min = simulation.min_messages ?? Math.ceil(max * MIN_SHARE_OF_MAX);
  return [min, max];
}

function MessageLimits({
  simulation,
  isEditing,
  onChange,
}: {
  simulation: Simulation;
  isEditing: boolean;
  onChange: (simulation: Simulation) => void;
}) {
  const [min, max] = messageLimits(simulation);
  if (!isEditing) {
    return (
      <Typography variant="body2">
        {SPEC_COPY.MESSAGE_LIMITS_SUMMARY(min, max)}
      </Typography>
    );
  }
  return (
    <Box>
      <Typography variant="subtitle2" component="p">
        {SPEC_COPY.MESSAGE_LIMITS}: {SPEC_COPY.MESSAGE_RANGE(min, max)}
      </Typography>
      <Box sx={{ px: 1 }}>
        <Slider
          value={[min, max]}
          min={1}
          max={MAX_MESSAGES}
          step={1}
          marks={LIMIT_MARKS}
          valueLabelDisplay="auto"
          disableSwap
          getAriaLabel={i =>
            i === 0 ? SPEC_COPY.MIN_MESSAGES : SPEC_COPY.MAX_MESSAGES
          }
          onChange={(_e, value) => {
            const [nextMin, nextMax] = value as number[];
            // Moving only the maximum keeps an unset minimum at its 80% default.
            onChange({
              ...simulation,
              min_messages:
                simulation.min_messages == null && nextMin === min
                  ? null
                  : nextMin,
              max_messages: nextMax,
            });
          }}
        />
      </Box>
      <Typography variant="caption" color="text.secondary">
        {SPEC_COPY.MESSAGE_LIMITS_HINT}
      </Typography>
    </Box>
  );
}

/** Whether Penelope carries the test on after its written messages, and how. */
export default function SimulationTab({
  draft,
  setDraft,
  isEditing,
  showErrors,
  editable,
  startEditing,
}: SimulationTabProps) {
  const [more, setMore] = React.useState(false);
  const moreId = React.useId();
  const { simulation } = draft;
  const setSimulation = (changes: Partial<Simulation>) =>
    setDraft({ ...draft, simulation: { ...simulation, ...changes } });

  if (!draft.simulate) {
    return (
      <Box
        sx={{
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          textAlign: 'center',
          gap: 1.5,
          py: 5,
          px: 2,
          border: theme => `1px dashed ${theme.palette.greyscale.border}`,
          borderRadius: BORDER_RADIUS.sm,
        }}
      >
        <PenelopeIcon size={4} />
        <Typography variant="subtitle1" component="h3">
          {SPEC_COPY.NO_SIMULATION}
        </Typography>
        <Typography variant="body2" color="text.secondary">
          {SPEC_COPY.NO_SIMULATION_HINT}
        </Typography>
        {editable && (
          <Button
            variant="outlined"
            startIcon={<AddIcon />}
            sx={{ mt: 1 }}
            onClick={() => {
              if (!isEditing) startEditing();
              setDraft({ ...draft, simulate: true });
            }}
          >
            {SPEC_COPY.SET_UP_SIMULATION}
          </Button>
        )}
      </Box>
    );
  }

  const goalMissing = showErrors && !simulation.goal?.trim();

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2.5 }}>
      <Box
        sx={{
          display: 'flex',
          gap: 1.5,
          alignItems: 'flex-start',
          p: 2,
          borderRadius: BORDER_RADIUS.sm,
          bgcolor: theme => theme.palette.greyscale.surface1,
          border: theme => `1px solid ${theme.palette.greyscale.border}`,
        }}
      >
        <PenelopeIcon decorative />
        <Typography variant="body2">{SPEC_COPY.PENELOPE_NOTE}</Typography>
      </Box>
      <SpecTextField
        label={SPEC_COPY.GOAL}
        value={simulation.goal}
        onChange={goal => setSimulation({ goal })}
        isEditing={isEditing}
        helperText={SPEC_COPY.GOAL_HINT}
        maxLength={MAX_GOAL_LENGTH}
        required
        alwaysShow
        error={goalMissing ? SPEC_COPY.SIMULATION_NEEDS_GOAL : null}
      />
      <SpecTextField
        label={SPEC_COPY.SCENARIO}
        value={simulation.scenario}
        onChange={scenario => setSimulation({ scenario })}
        isEditing={isEditing}
        helperText={SPEC_COPY.SCENARIO_HINT}
        maxLength={MAX_SCENARIO_LENGTH}
      />
      <SpecTextField
        label={SPEC_COPY.INSTRUCTIONS}
        value={simulation.instructions}
        onChange={instructions => setSimulation({ instructions })}
        isEditing={isEditing}
        helperText={SPEC_COPY.INSTRUCTIONS_HINT}
        maxLength={MAX_GUIDANCE_LENGTH}
      />
      <SpecTextField
        label={SPEC_COPY.RESTRICTIONS}
        value={simulation.restrictions}
        onChange={restrictions => setSimulation({ restrictions })}
        isEditing={isEditing}
        helperText={SPEC_COPY.RESTRICTIONS_HINT}
        maxLength={MAX_GUIDANCE_LENGTH}
      />
      <Box>
        <Link
          component="button"
          type="button"
          underline="hover"
          variant="body2"
          aria-expanded={more}
          aria-controls={moreId}
          onClick={() => setMore(!more)}
        >
          {more ? SPEC_COPY.FEWER_OPTIONS : SPEC_COPY.MORE_OPTIONS}
        </Link>
        <Collapse in={more} id={moreId}>
          <Box sx={{ mt: 1.5 }}>
            <MessageLimits
              simulation={simulation}
              isEditing={isEditing}
              onChange={next => setDraft({ ...draft, simulation: next })}
            />
          </Box>
        </Collapse>
      </Box>
      {isEditing && (
        <>
          <Divider />
          <Box>
            <Button
              color="error"
              variant="text"
              onClick={() => setDraft({ ...draft, simulate: false })}
            >
              {SPEC_COPY.REMOVE_SIMULATION}
            </Button>
          </Box>
        </>
      )}
    </Box>
  );
}
