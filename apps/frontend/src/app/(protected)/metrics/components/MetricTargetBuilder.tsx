'use client';

import * as React from 'react';
import Alert from '@mui/material/Alert';
import Autocomplete from '@mui/material/Autocomplete';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import InputAdornment from '@mui/material/InputAdornment';
import MenuItem from '@mui/material/MenuItem';
import TextField from '@mui/material/TextField';
import Typography from '@mui/material/Typography';
import AddIcon from '@mui/icons-material/Add';
import { useActiveProject } from '@/contexts/ActiveProjectContext';
import { useAnnounce } from '@/components/common/LiveAnnouncer';
import { useMetricTargetOptions } from '@/hooks/useLookups';
import {
  TARGET_AVAILABILITY_DAYS,
  TARGET_PREVIEW_TRACES,
  useMetricTargetPreview,
  useSpanAttributeCatalogue,
  useTargetAvailability,
} from '@/hooks/useMetricTargetBuilder';
import { useEndpointReport } from '@/hooks/useEndpointReport';
import { AGENT_NAME_ATTRIBUTE, AGENT_SPAN_TYPE } from '@/constants/span-types';
import { readActiveProjectId } from '@/utils/active-project';
import { type TargetApiError, targetApiError } from '@/utils/error-utils';
import type {
  ConditionOperatorChoice,
  MetricEstimateSubject,
  MetricTarget,
  MetricTargetAggregate,
  MetricTargetChoice,
  ReaderChoice,
  SpecialFieldChoice,
  TargetAvailabilityReport,
} from '@/utils/api-client/interfaces/metric';
import {
  defaultOperator,
  draftProblem,
  emptyCondition,
  fieldOptions as buildFieldOptions,
  isPerSpanTarget,
  isPerUnitTarget,
  readKeySuggestions,
  type RemovedPart,
  shareProblem,
  switchTarget,
  TARGET_AGGREGATE,
  targetFromDraft,
  targetKey,
  type TargetDraft,
  valueSuggestions,
} from '@/utils/metric-target-draft';
import { METRIC_TARGET, targetSpanKind } from '@/utils/metric-targets';
import { BORDER_RADIUS } from '@/styles/theme-constants';
import TargetChoiceRadios from './TargetChoiceRadios';
import TargetConditionRow from './TargetConditionRow';
import TargetAvailabilityPanel from './TargetAvailabilityPanel';
import TargetEstimatePanel from './TargetEstimatePanel';
import TargetPreviewPanel from './TargetPreviewPanel';
import TargetSummaryText from './TargetSummaryText';

interface MetricTargetBuilderProps {
  /** The targets to offer, "Custom spans" included when the metric takes it. */
  choices: MetricTargetChoice[];
  value: TargetDraft;
  onChange: (draft: TargetDraft) => void;
  /** The stored target and its summary, shown while the draft still equals it. */
  savedTarget?: MetricTarget | null;
  savedSummary?: string | null;
  /** Mark incomplete conditions (after a save attempt). */
  showErrors?: boolean;
  /** Told the summary of the draft as the API words it, once known. */
  onSummaryChange?: (summary: string | null) => void;
  /** The metric to estimate the cost of: a saved one or a draft. */
  estimateFor?: MetricEstimateSubject | null;
  /** A save's refusal of the target, shown on the condition it names. */
  saveError?: TargetApiError | null;
  /** Told when the preview refuses the target, and when it stops refusing it. */
  onTargetErrorChange?: (error: TargetApiError | null) => void;
}

/** The last "Start from" switch, while its target is still chosen, so it can be undone. */
interface LastSwitch {
  previous: TargetDraft;
  on: string;
  removed: RemovedPart[];
}

const PASS_RULE_LABELS: Record<MetricTargetAggregate, string> = {
  [TARGET_AGGREGATE.ALL]: 'all',
  [TARGET_AGGREGATE.ANY]: 'at least one',
  [TARGET_AGGREGATE.SHARE]: 'at least',
};

const NO_STRINGS: string[] = [];
const NO_READERS: ReaderChoice[] = [];
const NO_OPERATORS: ConditionOperatorChoice[] = [];
const NO_SPECIAL_FIELDS: SpecialFieldChoice[] = [];

function SectionLabel({
  id,
  children,
}: {
  id?: string;
  children: React.ReactNode;
}) {
  return (
    <Typography
      id={id}
      variant="overline"
      component="h3"
      color="text.secondary"
      sx={{ display: 'block', mb: 1 }}
    >
      {children}
    </Typography>
  );
}

/**
 * The endpoint whose recent traces hold most of what the target picks, null
 * when none holds any (the preview then reads the whole project).
 */
export function busiestEndpoint(
  report: TargetAvailabilityReport | undefined
): string | null {
  const best = (report?.endpoints ?? []).reduce<
    TargetAvailabilityReport['endpoints'][number] | null
  >((top, e) => (e.traces > (top?.traces ?? 0) ? e : top), null);
  return best?.endpoint_id ?? null;
}

/** "Inside agent": any name can be typed; the agents the traces hold are offered. */
function AgentField({
  value,
  onChange,
  endpointId,
  catalogueNames,
}: {
  value: string;
  onChange: (value: string) => void;
  /** The endpoint the preview reads, whose report names its agents. */
  endpointId: string | null;
  catalogueNames: string[];
}) {
  // The report is read only once the list is opened.
  const [opened, setOpened] = React.useState(false);
  const { data: report } = useEndpointReport(
    endpointId ?? '',
    TARGET_AVAILABILITY_DAYS,
    opened && !!endpointId
  );
  const options = React.useMemo(() => {
    const reported = endpointId
      ? (report?.kinds.find(k => k.kind === AGENT_SPAN_TYPE)?.names ?? []).map(
          n => n.name
        )
      : [];
    return [...new Set([...reported, ...catalogueNames])];
  }, [endpointId, report, catalogueNames]);
  return (
    <Autocomplete
      freeSolo
      size="small"
      options={options}
      inputValue={value}
      onInputChange={(_e, text) => onChange(text)}
      onOpen={() => setOpened(true)}
      renderInput={params => (
        <TextField
          {...params}
          label="Inside agent"
          helperText="Optional. Only spans under the agent with this name, at any depth."
        />
      )}
    />
  );
}

function unitNoun(on: string, choices: MetricTargetChoice[]) {
  if (on === METRIC_TARGET.TURN) return { one: 'turn', many: 'turns' };
  if (isPerSpanTarget(on, choices)) return { one: 'span', many: 'spans' };
  return { one: 'match', many: 'matches' };
}

/** A `read` field: the API's readers, then the kind's attribute keys; any key or event can be typed. */
function ReadField({
  label,
  value,
  onChange,
  readers,
  keys,
  helperText,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  readers: ReaderChoice[];
  keys: string[];
  helperText: string;
}) {
  const options = React.useMemo(
    () => [...readers.map(r => r.reader), ...keys],
    [readers, keys]
  );
  const readerLabels = React.useMemo(
    () => new Map(readers.map(r => [r.reader, r.label])),
    [readers]
  );
  return (
    <Autocomplete
      freeSolo
      size="small"
      options={options}
      inputValue={value}
      onInputChange={(_e, text) => onChange(text)}
      renderOption={(props, option) => {
        const { key, ...rest } = props;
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
                fontFamily: theme => theme.typography.fontFamilyCode,
              }}
            >
              {option}
            </Typography>
            {readerLabels.has(option) && (
              <Typography variant="caption" color="text.secondary">
                {readerLabels.get(option)}
              </Typography>
            )}
          </Box>
        );
      }}
      renderInput={params => (
        <TextField
          {...params}
          label={label}
          placeholder="Its own"
          helperText={helperText}
          sx={{
            '& input': { fontFamily: theme => theme.typography.fontFamilyCode },
          }}
        />
      )}
    />
  );
}

/**
 * The target section in build mode: start from a preset or custom spans, narrow
 * with conditions read from the project's recent spans, choose what the metric
 * reads and how the units' verdicts combine. The summary and the preview come
 * from the API, so they say exactly what evaluation will do.
 */
export default function MetricTargetBuilder({
  choices,
  value: draft,
  onChange,
  savedTarget,
  savedSummary,
  showErrors = false,
  onSummaryChange,
  estimateFor,
  saveError = null,
  onTargetErrorChange,
}: MetricTargetBuilderProps) {
  const a11yId = React.useId();
  const { activeProject } = useActiveProject();
  const projectId = activeProject?.id
    ? String(activeProject.id)
    : readActiveProjectId();
  const { data: options } = useMetricTargetOptions();
  const operators = options?.operators ?? NO_OPERATORS;
  const specialFields = options?.special_fields ?? NO_SPECIAL_FIELDS;
  const readers = options?.readers ?? NO_READERS;
  const eventPrefix = options?.event_prefix;
  const allTargets = options?.targets ?? choices;
  const { data: catalogue } = useSpanAttributeCatalogue(projectId);

  const selected = choices.find(c => c.on === draft.on);
  // The full registry, not the offered choices: a stored target no longer
  // offered keeps its fields.
  const perUnit = isPerUnitTarget(draft.on, allTargets);
  const perSpan = isPerSpanTarget(draft.on, allTargets);
  const isCustom = draft.on === METRIC_TARGET.SPAN;

  const target = React.useMemo(
    () => targetFromDraft(draft, allTargets, operators),
    [draft, allTargets, operators]
  );
  const problem = draftProblem(draft, allTargets, operators);
  const shareError = shareProblem(draft);
  const matchesSaved =
    !!savedTarget && targetKey(target) === targetKey(savedTarget);
  // Nothing is asked before the options arrive: the draft can still change then.
  const asked = options && !problem ? target : null;
  const availability = useTargetAvailability(projectId, asked);
  // Undefined: not chosen, so the busiest endpoint for this target, once known.
  const [chosenEndpoint, setChosenEndpoint] = React.useState<
    string | null | undefined
  >(undefined);
  const availabilitySettled =
    !!availability.error ||
    (!!availability.data &&
      !availability.pending &&
      !availability.isFetching &&
      !availability.isPlaceholderData);
  // While a changed target's availability loads, the preview keeps reading the endpoint
  // picked last instead of waiting for it; it reads again only if the pick changes.
  const [lastPicked, setLastPicked] = React.useState<string | null | undefined>(
    undefined
  );
  const picked = availabilitySettled
    ? busiestEndpoint(availability.data)
    : lastPicked;
  React.useEffect(() => {
    if (availabilitySettled) setLastPicked(picked);
  }, [availabilitySettled, picked]);
  const endpointId = chosenEndpoint !== undefined ? chosenEndpoint : picked;
  const preview = useMetricTargetPreview(projectId, asked, {
    subject: estimateFor ?? null,
    endpointId: endpointId ?? null,
    ready: endpointId !== undefined || !projectId,
  });
  const previewStale = preview.targetStale;
  const previewSummary =
    preview.data && !preview.targetStale
      ? (preview.data.target_summary ?? null)
      : null;
  const summary = matchesSaved
    ? (savedSummary ?? previewSummary)
    : problem
      ? null
      : previewSummary;

  React.useEffect(() => {
    onSummaryChange?.(summary);
  }, [summary, onSummaryChange]);

  // The last answered refusal stays while the next check is on its way, so Next
  // stays blocked and the row's alert isn't read out again on every edit.
  const lastRefusal = React.useRef<TargetApiError | null>(null);
  if (problem) lastRefusal.current = null;
  else if (!preview.targetStale && !preview.isFetching) {
    lastRefusal.current = targetApiError(preview.error);
  }
  const previewRefusal = lastRefusal.current;
  const refusalKey = previewRefusal
    ? `${previewRefusal.condition}:${previewRefusal.message}`
    : '';
  React.useEffect(() => {
    onTargetErrorChange?.(refusalKey ? previewRefusal : null);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- refusalKey stands for previewRefusal
  }, [refusalKey, onTargetErrorChange]);
  const targetError = previewRefusal ?? saveError;

  const agentNames = React.useMemo(
    () => valueSuggestions(AGENT_NAME_ATTRIBUTE, catalogue),
    [catalogue]
  );
  const fieldOptionList = React.useMemo(
    () => buildFieldOptions(specialFields, catalogue, allTargets),
    [specialFields, catalogue, allTargets]
  );
  const spanKind = targetSpanKind(target, allTargets);
  const readKeys = React.useMemo(
    () => readKeySuggestions(catalogue, spanKind),
    [catalogue, spanKind]
  );

  const [lastSwitch, setLastSwitch] = React.useState<LastSwitch | null>(null);
  // Any other edit ends the chance to undo the switch, so Undo never drops it.
  const update = (patch: Partial<TargetDraft>) => {
    setLastSwitch(null);
    onChange({ ...draft, ...patch });
  };
  const announce = useAnnounce();
  const startFrom = React.useRef<HTMLDivElement>(null);
  const choose = (on: string) => {
    const { draft: next, removed } = switchTarget(
      draft,
      on,
      allTargets,
      operators
    );
    setLastSwitch(removed.length ? { previous: draft, on, removed } : null);
    if (removed.length) {
      announce(
        `Removed: ${removed.map(r => `${r.part}. ${r.reason}`).join(' ')}`
      );
    }
    onChange(next);
  };
  const undoSwitch = () => {
    if (!lastSwitch) return;
    onChange(lastSwitch.previous);
    setLastSwitch(null);
    announce('The previous target and its conditions are back.');
    // The Undo button goes with the note, so focus returns to the chosen target.
    window.setTimeout(() =>
      startFrom.current
        ?.querySelector<HTMLElement>('[role="radio"][aria-checked="true"]')
        ?.focus()
    );
  };
  const switchNote = lastSwitch?.on === draft.on ? lastSwitch : null;

  // After a row is removed, focus moves to the next row's remove button, else
  // the previous one's, else "Add condition", never to the page's top.
  const removeButtons = React.useRef(new Map<string, HTMLButtonElement>());
  const addButton = React.useRef<HTMLButtonElement>(null);
  const focusAfterRemove = React.useRef<string | null | undefined>(undefined);
  React.useEffect(() => {
    const next = focusAfterRemove.current;
    if (next === undefined) return;
    focusAfterRemove.current = undefined;
    const button = next ? removeButtons.current.get(next) : addButton.current;
    button?.focus();
  }, [draft.conditions]);

  const removeCondition = (index: number) => {
    const rows = draft.conditions;
    focusAfterRemove.current =
      rows[index + 1]?.id ?? rows[index - 1]?.id ?? null;
    update({ conditions: rows.filter((_c, i) => i !== index) });
  };

  const unit = unitNoun(draft.on, allTargets);
  const previewBlocked = problem
    ? 'The preview runs once the target is complete.'
    : null;
  const noSummaryText =
    problem ??
    (projectId
      ? 'The summary appears with the preview.'
      : 'The summary appears once the metric is saved.');

  return (
    <Box
      data-testid="metric-target-builder"
      sx={{
        display: 'grid',
        gridTemplateColumns: { xs: '1fr', md: 'minmax(0, 2fr) minmax(0, 1fr)' },
        gap: 3,
        alignItems: 'start',
      }}
    >
      <Box
        sx={{ display: 'flex', flexDirection: 'column', gap: 3, minWidth: 0 }}
      >
        <Box>
          <SectionLabel id={`${a11yId}-start`}>Start from</SectionLabel>
          <Box ref={startFrom}>
            <TargetChoiceRadios
              labelledBy={`${a11yId}-start`}
              choices={choices}
              registry={allTargets}
              value={draft.on}
              onChange={choose}
            />
          </Box>
          {selected && (
            <Typography
              variant="body2"
              color="text.secondary"
              sx={{ mt: 1 }}
              data-testid="metric-target-description"
            >
              {selected.description}
            </Typography>
          )}
          {switchNote && (
            // Announced through the live announcer when it appears, so not a live region.
            <Alert
              severity="info"
              role="note"
              data-testid="target-switch-note"
              sx={{ mt: 1.5 }}
              action={
                <Button color="inherit" size="small" onClick={undoSwitch}>
                  Undo
                </Button>
              }
            >
              {switchNote.removed.length === 1
                ? 'This no longer applies, so it was removed:'
                : 'These no longer apply, so they were removed:'}
              <Box component="ul" sx={{ m: 0, pl: 2.5 }}>
                {switchNote.removed.map(({ part, reason }) => (
                  <li key={`${part} ${reason}`}>
                    {part}. {reason}
                  </li>
                ))}
              </Box>
            </Alert>
          )}
        </Box>

        {perSpan && (
          <Box
            sx={{
              display: 'grid',
              gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' },
              gap: 2,
            }}
          >
            {!isCustom && (
              <TextField
                size="small"
                label="Name"
                value={draft.name}
                onChange={e => update({ name: e.target.value })}
                helperText="Optional. Only spans with this tool, agent or model name."
              />
            )}
            <AgentField
              value={draft.within}
              onChange={within => update({ within })}
              endpointId={endpointId ?? null}
              catalogueNames={agentNames}
            />
          </Box>
        )}

        {perUnit && (
          <Box>
            <SectionLabel id={`${a11yId}-where`}>
              {isCustom
                ? 'Judge each span where'
                : `Only ${unit.many} where (optional)`}
            </SectionLabel>
            <Box
              role="group"
              aria-labelledby={`${a11yId}-where`}
              sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}
            >
              {draft.conditions.map((condition, i) => (
                <TargetConditionRow
                  key={condition.id}
                  index={i + 1}
                  condition={condition}
                  operators={operators}
                  specialFields={specialFields}
                  fieldOptions={fieldOptionList}
                  suggestions={
                    condition.field
                      ? valueSuggestions(condition.field, catalogue)
                      : NO_STRINGS
                  }
                  showErrors={showErrors}
                  apiError={
                    targetError?.condition === i + 1
                      ? targetError.message
                      : null
                  }
                  onChange={next =>
                    update({
                      conditions: draft.conditions.map(c =>
                        c.id === condition.id ? next : c
                      ),
                    })
                  }
                  onRemove={() => removeCondition(i)}
                  removeButtonRef={button => {
                    if (button) removeButtons.current.set(condition.id, button);
                    else removeButtons.current.delete(condition.id);
                  }}
                />
              ))}
              <Box>
                <Button
                  ref={addButton}
                  size="small"
                  startIcon={<AddIcon />}
                  onClick={() =>
                    update({
                      conditions: [
                        ...draft.conditions,
                        emptyCondition(defaultOperator(operators)),
                      ],
                    })
                  }
                  disabled={operators.length === 0}
                >
                  Add condition
                </Button>
              </Box>
            </Box>
          </Box>
        )}

        {perUnit && (
          <Box
            sx={{
              display: 'grid',
              gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' },
              gap: 2,
            }}
          >
            <ReadField
              label="The metric reads as input"
              value={draft.readInput}
              onChange={readInput => update({ readInput })}
              readers={readers}
              keys={readKeys}
              helperText={`Empty: the ${unit.one}'s own input. Or an attribute key${
                eventPrefix ? `, or ${eventPrefix}<name> for an event` : ''
              }.`}
            />
            <ReadField
              label="And as output"
              value={draft.readOutput}
              onChange={readOutput => update({ readOutput })}
              readers={readers}
              keys={readKeys}
              helperText={`Empty: the ${unit.one}'s own output.`}
            />
          </Box>
        )}

        {perUnit && (
          <Box
            role="group"
            aria-label="Pass rule"
            sx={{
              display: 'flex',
              flexWrap: 'wrap',
              alignItems: 'center',
              gap: 1,
            }}
          >
            <Typography variant="body1">The metric passes when</Typography>
            <TextField
              select
              size="small"
              value={draft.aggregate}
              onChange={e =>
                update({ aggregate: e.target.value as MetricTargetAggregate })
              }
              slotProps={{
                htmlInput: { 'aria-label': 'How many must pass' },
              }}
            >
              {Object.values(TARGET_AGGREGATE).map(aggregate => (
                <MenuItem key={aggregate} value={aggregate}>
                  {PASS_RULE_LABELS[aggregate]}
                </MenuItem>
              ))}
            </TextField>
            {draft.aggregate === TARGET_AGGREGATE.SHARE && (
              <TextField
                size="small"
                value={draft.minSharePercent}
                onChange={e => update({ minSharePercent: e.target.value })}
                error={!!shareError}
                helperText={shareError ?? undefined}
                sx={{ width: theme => theme.spacing(12) }}
                slotProps={{
                  htmlInput: {
                    inputMode: 'decimal',
                    'aria-label': 'Share that must pass, in percent',
                  },
                  input: {
                    endAdornment: (
                      <InputAdornment position="end">%</InputAdornment>
                    ),
                  },
                }}
              />
            )}
            <Typography variant="body1">
              of the matching {unit.many} pass.
            </Typography>
          </Box>
        )}

        <Box
          data-testid="target-summary"
          sx={{
            p: 2,
            bgcolor: 'action.hover',
            borderRadius: BORDER_RADIUS.sm,
          }}
        >
          {problem && showErrors ? (
            <Typography variant="body2" color="error.main" role="alert">
              {problem}
            </Typography>
          ) : targetError && targetError.condition === null ? (
            <Typography variant="body2" color="error.main" role="alert">
              {targetError.message}
            </Typography>
          ) : summary ? (
            <Typography variant="body2">
              Judges <TargetSummaryText summary={summary} />.
              {perUnit && ' A trace where it picks nothing is not applicable.'}
            </Typography>
          ) : (
            <Typography variant="body2" color="text.secondary">
              {noSummaryText}
            </Typography>
          )}
        </Box>
      </Box>

      <Box
        sx={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}
      >
        <TargetPreviewPanel
          preview={preview.data}
          stale={previewStale}
          loading={preview.isLoading}
          error={problem ? null : preview.error}
          blocked={previewBlocked}
          noProject={!projectId}
          traces={TARGET_PREVIEW_TRACES}
          unitNoun={unit}
          endpoints={availability.data?.endpoints}
          endpointId={endpointId}
          endpointChosen={chosenEndpoint !== undefined}
          onEndpointChange={setChosenEndpoint}
        />
        {estimateFor && projectId && (
          <TargetEstimatePanel
            // Another target's figures are never shown beside this one's preview.
            estimate={preview.targetStale ? undefined : preview.data?.estimate}
            stale={preview.estimateStale}
            traces={preview.data?.traces}
            error={problem ? null : preview.error}
            blocked={previewBlocked}
          />
        )}
        <TargetAvailabilityPanel
          report={availability.data}
          stale={availability.pending || availability.isFetching}
          error={problem ? null : availability.error}
          blocked={previewBlocked}
          noProject={!projectId}
          days={TARGET_AVAILABILITY_DAYS}
        />
      </Box>
    </Box>
  );
}
