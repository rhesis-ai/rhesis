'use client';

import * as React from 'react';
import Autocomplete from '@mui/material/Autocomplete';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import MenuItem from '@mui/material/MenuItem';
import TextField from '@mui/material/TextField';
import Typography from '@mui/material/Typography';
import AutoFixHighIcon from '@mui/icons-material/AutoFixHigh';
import ExpandLessIcon from '@mui/icons-material/ExpandLess';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import SegmentedControl, {
  type Segment,
} from '@/components/common/SegmentedControl';
import { AGENT_SPAN_TYPE, getSpanTypeInfo } from '@/constants/span-types';
import type { MetricTargetChoice } from '@/utils/api-client/interfaces/metric';
import type { StepName } from '@/utils/metric-target-draft';
import { TARGET_BUTTON_SX } from '@/app/(protected)/metrics/components/target-button-sx';
import { getMetricTargetIcon, METRIC_TARGET } from '@/utils/metric-targets';
import { FIELD_COLUMN_SX } from '@/app/(protected)/metrics/components/TargetConditionRow';

/** "What should this metric judge?": the answers, a step standing for every per-span preset. */
export const TARGET_CHOICE = {
  TURN: METRIC_TARGET.TURN,
  CONVERSATION: METRIC_TARGET.CONVERSATION,
  STEP: 'step',
} as const;

/** The step kinds, most used first; a preset not listed follows them. */
const STEP_ORDER: string[] = [
  METRIC_TARGET.TOOL_CALL,
  METRIC_TARGET.RETRIEVAL,
  METRIC_TARGET.MODEL_CALL,
  METRIC_TARGET.AGENT,
  METRIC_TARGET.GUARDRAIL,
  METRIC_TARGET.EFFECT,
];

const MAIN_LABELS: Record<string, string> = {
  [TARGET_CHOICE.TURN]: 'Each turn',
  [TARGET_CHOICE.CONVERSATION]: 'The whole conversation',
  [TARGET_CHOICE.STEP]: 'A step inside your agent',
};

const AgentIcon = getSpanTypeInfo(AGENT_SPAN_TYPE).icon;

/** A unit in words, as the registry names it; "match" for a target judged once. */
export function unitNoun(choice: MetricTargetChoice | undefined): {
  one: string;
  many: string;
} {
  if (!choice?.noun) return { one: 'match', many: 'matches' };
  return { one: choice.noun, many: choice.noun_plural ?? `${choice.noun}s` };
}

/** "Tool call" for "Each tool call". */
function stepLabel(choice: MetricTargetChoice): string {
  const label = choice.label.replace(/^Each /, '');
  return label.charAt(0).toUpperCase() + label.slice(1);
}

/** The step presets offered, Tool call first. */
export function stepChoices(
  choices: MetricTargetChoice[]
): MetricTargetChoice[] {
  const steps = choices.filter(c => c.per_span && c.on !== METRIC_TARGET.SPAN);
  const rank = (c: MetricTargetChoice) => {
    const at = STEP_ORDER.indexOf(c.on);
    return at === -1 ? STEP_ORDER.length : at;
  };
  return [...steps].sort((a, b) => rank(a) - rank(b));
}

/** The answer a target gives to the first question; another target is its own answer. */
export function targetChoiceOf(
  on: string,
  registry: MetricTargetChoice[]
): string {
  if (on === METRIC_TARGET.SPAN) return on;
  if (registry.find(c => c.on === on)?.per_span) return TARGET_CHOICE.STEP;
  return on;
}

interface TargetChoiceFieldProps {
  /** The targets offered, "Custom spans" included when the metric takes it. */
  choices: MetricTargetChoice[];
  /** The full registry, for each target's icon and kind. */
  registry: MetricTargetChoice[];
  value: string;
  onChoose: (on: string) => void;
  /** The step's name ("Which one?"); only read for a step. */
  name: string;
  /** The step's other names; with any, it judges each of them. */
  moreNames?: string[];
  onNamesChange: (names: string[]) => void;
  /** Names the recent traces hold for the chosen step's kind. */
  names: StepName[];
  /** Under the question, such as the note a switch left. */
  children?: React.ReactNode;
  /** Describe is chosen: its panel stands in for the step's controls. */
  describing?: boolean;
  /** Offers Describe as the last choice, which opens describe mode. */
  onDescribe?: () => void;
  /**
   * What a description built, in one AI frame under the question: this header,
   * then "Judges" and the step's controls, then `frameBody`. Changes made in it
   * go to `onChooseInFrame`, which keeps Describe chosen.
   */
  frame?: {
    header: React.ReactNode;
    body: React.ReactNode;
    onChoose: (on: string) => void;
  };
  /** A saved target is followed: its frame stands in for the step's controls. */
  following?: boolean;
  /** Beside "More targets": the button that picks a saved target. */
  savedTargetButton?: React.ReactNode;
  /** The first question, when it isn't about a metric (a saved target's page). */
  question?: string;
}

/** The last choice, which reads a target from a description instead. */
export const DESCRIBE_CHOICE = 'describe';
const DESCRIBE_SEGMENT: Segment<string> = {
  value: DESCRIBE_CHOICE,
  label: 'Describe',
  icon: <AutoFixHighIcon fontSize="inherit" />,
};

/**
 * "What should this metric judge?" as a segmented control: each turn, the
 * whole conversation or a step inside the agent, with "More targets" adding
 * the rest. A step asks its kind, then which one by name.
 */
const TargetChoiceField = React.forwardRef<
  HTMLDivElement,
  TargetChoiceFieldProps
>(function TargetChoiceField(
  {
    choices,
    registry,
    value,
    onChoose,
    name,
    moreNames = [],
    onNamesChange,
    names,
    describing = false,
    onDescribe,
    frame,
    children,
    following = false,
    savedTargetButton,
    question = 'What should this metric judge?',
  },
  ref
) {
  const a11yId = React.useId();
  const [moreOpen, setMoreOpen] = React.useState(false);
  // A stored target the metric no longer offers stays shown, and chosen.
  const shown = choices.some(c => c.on === value)
    ? choices
    : [...choices, ...registry.filter(c => c.on === value)];
  const offered = new Set(shown.map(c => c.on));
  const steps = stepChoices(shown);
  const chosen = targetChoiceOf(value, registry);
  const isStep = chosen === TARGET_CHOICE.STEP;

  const main: Segment<string>[] = [
    ...[TARGET_CHOICE.TURN, TARGET_CHOICE.CONVERSATION]
      .filter(on => offered.has(on))
      .map(on => ({
        value: on as string,
        label: MAIN_LABELS[on],
        icon: getMetricTargetIcon(on, registry, 'inherit'),
      })),
    ...(steps.length
      ? [
          {
            value: TARGET_CHOICE.STEP as string,
            label: MAIN_LABELS[TARGET_CHOICE.STEP],
            icon: <AgentIcon fontSize="inherit" />,
          },
        ]
      : []),
  ];
  const more: Segment<string>[] = shown
    .filter(
      c =>
        !c.per_span &&
        c.on !== TARGET_CHOICE.TURN &&
        c.on !== TARGET_CHOICE.CONVERSATION
    )
    .concat(shown.filter(c => c.on === METRIC_TARGET.SPAN))
    .map(c => ({
      value: c.on,
      label: c.label,
      icon: getMetricTargetIcon(c.on, registry, 'inherit'),
    }));
  const chosenIsMore = more.some(s => s.value === chosen);
  const moreShown = moreOpen || chosenIsMore;

  /** An answer as the target it picks: a step keeps its kind, else the first kind. */
  const targetOf = (answer: string) =>
    answer !== TARGET_CHOICE.STEP
      ? answer
      : isStep
        ? value
        : (steps[0]?.on ?? value);
  const choose = (answer: string) => {
    if (answer === DESCRIBE_CHOICE) onDescribe?.();
    else if (
      answer !== TARGET_CHOICE.STEP ||
      !isStep ||
      describing ||
      following
    )
      onChoose(targetOf(answer));
  };
  const pickKind = frame ? frame.onChoose : onChoose;

  const stepChoice = registry.find(c => c.on === value);
  const noun = unitNoun(stepChoice);

  const kindControl = (
    <Box>
      <Typography
        id={`${a11yId}-kind`}
        variant="body2"
        sx={{ fontWeight: 'medium', mb: 1 }}
      >
        Kind of step
      </Typography>
      <SegmentedControl
        labelledBy={`${a11yId}-kind`}
        segments={steps.map(c => ({
          value: c.on,
          label: stepLabel(c),
          icon: getMetricTargetIcon(c.on, registry, 'inherit'),
        }))}
        value={value}
        onChange={pickKind}
        data-testid="target-step-kind"
      />
    </Box>
  );
  const whichOne = (
    <Box sx={FIELD_COLUMN_SX} data-testid="target-step-names">
      <Autocomplete
        multiple
        freeSolo
        // A name typed and left without Enter is kept.
        autoSelect
        size="small"
        limitTags={3}
        options={names.map(n => n.name)}
        value={[name, ...moreNames].filter(n => n.trim())}
        onChange={(_e, next) => onNamesChange(next.map(String))}
        renderOption={(props, option) => {
          const { key, ...rest } = props;
          const count = names.find(n => n.name === option)?.count;
          return (
            <Box
              component="li"
              key={key}
              {...rest}
              sx={{ display: 'flex', gap: 2 }}
            >
              <Typography
                variant="body2"
                sx={{
                  flex: 1,
                  minWidth: 0,
                  overflowWrap: 'anywhere',
                  fontFamily: theme => theme.typography.fontFamilyCode,
                }}
              >
                {option}
              </Typography>
              {count !== undefined && (
                <Typography variant="caption" color="text.secondary">
                  {count} recent {count === 1 ? noun.one : noun.many}
                </Typography>
              )}
            </Box>
          );
        }}
        renderInput={params => (
          <TextField
            {...params}
            label="Which one?"
            placeholder={name.trim() ? undefined : `Any ${noun.one}`}
            helperText={
              names.length
                ? `Names from your recent traces; pick one or more. Leave empty to judge every ${noun.one}.`
                : `Names appear here once traces with ${noun.many} arrive.`
            }
            slotProps={{
              inputLabel: { ...params.InputLabelProps, shrink: true },
            }}
            sx={{
              '& input': {
                fontFamily: theme => theme.typography.fontFamilyCode,
              },
            }}
          />
        )}
      />
    </Box>
  );

  return (
    <Box ref={ref} sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      <Box>
        <Typography
          id={`${a11yId}-question`}
          variant="body2"
          color="text.secondary"
          sx={{ mb: 1 }}
        >
          {question}
        </Typography>
        <Box
          sx={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            gap: 1,
          }}
        >
          <SegmentedControl
            labelledBy={`${a11yId}-question`}
            segments={[
              ...main,
              ...(moreShown ? more : []),
              ...(onDescribe ? [DESCRIBE_SEGMENT] : []),
            ]}
            value={describing ? DESCRIBE_CHOICE : chosen}
            onChange={choose}
            data-testid="target-choice"
          />
          {/* Hidden while one of the extra targets is chosen: it can't fold away. */}
          {more.length > 0 && !chosenIsMore && (
            <Button
              size="small"
              onClick={() => setMoreOpen(open => !open)}
              endIcon={moreShown ? <ExpandLessIcon /> : <ExpandMoreIcon />}
              aria-expanded={moreShown}
              sx={TARGET_BUTTON_SX}
            >
              {moreShown ? 'Fewer targets' : 'More targets'}
            </Button>
          )}
          {savedTargetButton}
        </Box>
        {children}
      </Box>

      {isStep && !describing && !following && (
        <Box
          data-testid="target-step"
          sx={{
            display: 'flex',
            flexDirection: 'column',
            gap: 2,
            pl: { md: 2 },
            borderLeft: { md: 1 },
            borderColor: { md: 'divider' },
          }}
        >
          {kindControl}
          {whichOne}
        </Box>
      )}
      {frame && (
        <Box
          component="section"
          aria-label="Built from your description"
          data-testid="target-describe-frame"
          sx={{
            border: theme =>
              `${theme.spacing(0.1875)} solid ${theme.palette.primary.main}`,
            borderRadius: 1,
            overflow: 'hidden',
          }}
        >
          {frame.header}
          <Box sx={{ p: 2, display: 'flex', flexDirection: 'column', gap: 2 }}>
            <Box
              sx={{
                display: 'flex',
                flexWrap: 'wrap',
                alignItems: 'flex-end',
                gap: 2,
              }}
            >
              <TextField
                select
                size="small"
                label="Judges"
                value={chosen}
                onChange={event => frame.onChoose(targetOf(event.target.value))}
                data-testid="target-frame-judges"
                sx={{ minWidth: theme => theme.spacing(32) }}
                slotProps={{ inputLabel: { shrink: true } }}
              >
                {[...main, ...more].map(segment => (
                  <MenuItem key={segment.value} value={segment.value}>
                    {segment.label}
                  </MenuItem>
                ))}
              </TextField>
              {isStep && kindControl}
            </Box>
            {isStep && whichOne}
            {frame.body}
          </Box>
        </Box>
      )}
    </Box>
  );
});

export default TargetChoiceField;
