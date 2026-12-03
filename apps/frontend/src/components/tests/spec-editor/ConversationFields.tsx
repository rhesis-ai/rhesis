'use client';

import * as React from 'react';
import { Box, Chip, Slider, Switch, Typography } from '@mui/material';
import ViewField from '@/components/common/ViewField';
import type { MetricTarget } from '@/utils/api-client/interfaces/metric';
import {
  DEFAULT_MAX_TURNS,
  MAX_GOAL_LENGTH,
  MAX_GUIDANCE_LENGTH,
  MAX_SCENARIO_LENGTH,
  MAX_TURNS,
  type Simulation,
} from '@/utils/api-client/interfaces/test-spec';
import { METRIC_TARGET } from '@/utils/metric-targets';
import { pinnedTurn } from '@/utils/test-spec';
import type { SpecDraft } from './spec-draft';
import SpecTextField from './SpecTextField';
import TestMetricList from './TestMetricList';
import ToolCallsField from './ToolCallsField';
import { SPEC_COPY } from './strings';

const CONVERSATION_TARGET: MetricTarget = { on: METRIC_TARGET.CONVERSATION };
const TURN_MARKS = [1, 10, 25, MAX_TURNS].map(value => ({
  value,
  label: String(value),
}));
// Penelope's own default when no minimum is set.
const MIN_SHARE_OF_MAX = 0.8;

interface ConversationFieldsProps {
  draft: SpecDraft;
  setDraft: (next: SpecDraft) => void;
  isEditing: boolean;
  showErrors: boolean;
}

function TurnLimits({
  simulation,
  isEditing,
  onChange,
}: {
  simulation: Simulation;
  isEditing: boolean;
  onChange: (simulation: Simulation) => void;
}) {
  const labelId = React.useId();
  const max = simulation.max_turns ?? DEFAULT_MAX_TURNS;
  const min = simulation.min_turns ?? Math.ceil(max * MIN_SHARE_OF_MAX);
  if (!isEditing) {
    return (
      <ViewField
        label={SPEC_COPY.TURN_LIMITS}
        value={SPEC_COPY.TURN_RANGE(min, max)}
        helperText={SPEC_COPY.TURN_LIMITS_HINT}
      />
    );
  }
  return (
    <Box>
      <Typography id={labelId} variant="subtitle2" component="p">
        {SPEC_COPY.TURN_LIMITS}: {SPEC_COPY.TURN_RANGE(min, max)}
      </Typography>
      <Box sx={{ px: 1 }}>
        <Slider
          value={[min, max]}
          min={1}
          max={MAX_TURNS}
          step={1}
          marks={TURN_MARKS}
          valueLabelDisplay="auto"
          disableSwap
          getAriaLabel={i =>
            i === 0 ? SPEC_COPY.MIN_TURNS : SPEC_COPY.MAX_TURNS
          }
          onChange={(_e, value) => {
            const [nextMin, nextMax] = value as number[];
            // Moving only the maximum keeps an unset minimum at its 80% default.
            onChange({
              ...simulation,
              min_turns:
                simulation.min_turns == null && nextMin === min
                  ? null
                  : nextMin,
              max_turns: nextMax,
            });
          }}
        />
      </Box>
      <Typography variant="caption" color="text.secondary">
        {SPEC_COPY.TURN_LIMITS_HINT}
      </Typography>
    </Box>
  );
}

/** "Whole conversation" (goal, restrictions, tool calls, metrics) and the simulation switch. */
export default function ConversationFields({
  draft,
  setDraft,
  isEditing,
  showErrors,
}: ConversationFieldsProps) {
  const headingId = React.useId();
  const simulationId = React.useId();
  const simulationHintId = React.useId();
  const { expect, simulation } = draft;
  const hasGoal = !!expect.goal?.trim();
  const setExpect = (changes: Partial<SpecDraft['expect']>) =>
    setDraft({ ...draft, expect: { ...expect, ...changes } });
  const setSimulation = (changes: Partial<Simulation>) =>
    setDraft({ ...draft, simulation: { ...simulation, ...changes } });
  const conversationMetrics = draft.metrics.filter(m => pinnedTurn(m) === null);
  const goalError =
    showErrors && draft.simulate && !hasGoal
      ? SPEC_COPY.SIMULATION_NEEDS_GOAL
      : null;

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
      <Box
        component="section"
        aria-labelledby={headingId}
        sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}
      >
        <Box>
          <Typography id={headingId} variant="subtitle1" component="h3">
            {SPEC_COPY.WHOLE_CONVERSATION}
          </Typography>
          <Typography variant="caption" color="text.secondary">
            {SPEC_COPY.WHOLE_CONVERSATION_HINT}
          </Typography>
        </Box>
        <SpecTextField
          label={SPEC_COPY.GOAL}
          value={expect.goal}
          onChange={goal => setExpect({ goal })}
          isEditing={isEditing}
          helperText={SPEC_COPY.GOAL_HINT}
          maxLength={MAX_GOAL_LENGTH}
          required={draft.simulate}
          error={goalError}
        />
        <SpecTextField
          label={SPEC_COPY.RESTRICTIONS}
          value={expect.restrictions}
          onChange={restrictions => setExpect({ restrictions })}
          isEditing={isEditing}
          helperText={SPEC_COPY.RESTRICTIONS_HINT}
          maxLength={MAX_GUIDANCE_LENGTH}
        />
        <ToolCallsField
          list={draft.calls}
          onChange={list => setDraft({ ...draft, calls: list })}
          label={SPEC_COPY.CONVERSATION_TOOL_CALLS}
          idPrefix="conversation-calls"
          isEditing={isEditing}
          showErrors={showErrors}
        />
        <TestMetricList
          label={SPEC_COPY.CONVERSATION_METRICS}
          metrics={conversationMetrics}
          allMetrics={draft.metrics}
          defaultTarget={CONVERSATION_TARGET}
          isEditing={isEditing}
          onChange={metrics => setDraft({ ...draft, metrics })}
        />
      </Box>

      <Box
        component="section"
        aria-labelledby={simulationId}
        sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}
      >
        <Box>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <Typography id={simulationId} variant="subtitle1" component="h3">
              {SPEC_COPY.SIMULATION}
            </Typography>
            {isEditing ? (
              <Switch
                checked={draft.simulate}
                disabled={!draft.simulate && !hasGoal}
                onChange={e =>
                  setDraft({ ...draft, simulate: e.target.checked })
                }
                slotProps={{
                  input: {
                    'aria-labelledby': simulationId,
                    'aria-describedby': simulationHintId,
                  },
                }}
              />
            ) : (
              <Chip
                size="small"
                variant="outlined"
                label={draft.simulate ? SPEC_COPY.ON : SPEC_COPY.OFF}
              />
            )}
          </Box>
          <Typography
            id={simulationHintId}
            variant="caption"
            color="text.secondary"
            component="p"
          >
            {isEditing && !draft.simulate && !hasGoal
              ? SPEC_COPY.SIMULATION_NEEDS_GOAL
              : SPEC_COPY.SIMULATION_HINT}
          </Typography>
        </Box>
        {draft.simulate && (
          <>
            <SpecTextField
              label={SPEC_COPY.INSTRUCTIONS}
              value={simulation.instructions}
              onChange={instructions => setSimulation({ instructions })}
              isEditing={isEditing}
              helperText={SPEC_COPY.INSTRUCTIONS_HINT}
              maxLength={MAX_GUIDANCE_LENGTH}
            />
            <SpecTextField
              label={SPEC_COPY.SCENARIO}
              value={simulation.scenario}
              onChange={scenario => setSimulation({ scenario })}
              isEditing={isEditing}
              helperText={SPEC_COPY.SCENARIO_HINT}
              maxLength={MAX_SCENARIO_LENGTH}
            />
            <TurnLimits
              simulation={simulation}
              isEditing={isEditing}
              onChange={next => setDraft({ ...draft, simulation: next })}
            />
          </>
        )}
      </Box>
    </Box>
  );
}
