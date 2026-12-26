'use client';

import * as React from 'react';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Collapse from '@mui/material/Collapse';
import Skeleton from '@mui/material/Skeleton';
import Typography from '@mui/material/Typography';
import AddIcon from '@mui/icons-material/Add';
import ExpandLessIcon from '@mui/icons-material/ExpandLess';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import ManageSearchIcon from '@mui/icons-material/ManageSearch';
import TuneOutlinedIcon from '@mui/icons-material/TuneOutlined';
import { useActiveProject } from '@/contexts/ActiveProjectContext';
import { useAnnounce } from '@/components/common/LiveAnnouncer';
import { useMetricTargetOptions } from '@/hooks/useLookups';
import {
  TARGET_AVAILABILITY_DAYS,
  TARGET_PREVIEW_TRACES,
  useMetricTargetPreview,
  usePreloadTargetWords,
  useSpanAttributeCatalogue,
  useTargetAvailability,
  useTargetWords,
} from '@/hooks/useMetricTargetBuilder';
import { AGENT_NAME_ATTRIBUTE } from '@/constants/span-types';
import { readActiveProjectId } from '@/utils/active-project';
import { type TargetApiError, targetApiError } from '@/utils/error-utils';
import type {
  ConditionOperatorChoice,
  MetricEstimateSubject,
  MetricTarget,
  MetricTargetChoice,
  MetricTargetDescription,
  ReaderChoice,
  SpecialFieldChoice,
  TargetAvailabilityReport,
} from '@/utils/api-client/interfaces/metric';
import {
  conditionFromDraft,
  defaultOperator,
  draftFromTarget,
  draftProblem,
  withNames,
  emptyCondition,
  fieldOptions as buildFieldOptions,
  followSavedTarget,
  isPerSpanTarget,
  isPerUnitTarget,
  readKeySuggestions,
  refinedParts,
  type RemovedPart,
  shareProblem,
  stepNames,
  switchTarget,
  targetFromDraft,
  targetKey,
  type TargetDraft,
  unknownAttributeKeys,
  valueSuggestions,
} from '@/utils/metric-target-draft';
import { METRIC_TARGET, targetSpanKind } from '@/utils/metric-targets';
import { BORDER_RADIUS } from '@/styles/theme-constants';
import TargetDescribeField, {
  DescribeFrameHeader,
} from '@/app/(protected)/metrics/components/TargetDescribeField';
import {
  PRIMARY_ON_GREY,
  TARGET_BUTTON_SX,
} from '@/app/(protected)/metrics/components/target-button-sx';
import TargetChoiceField, {
  unitNoun,
} from '@/app/(protected)/metrics/components/TargetChoiceField';
import TargetConditionRow, {
  ConditionGridHeader,
} from '@/app/(protected)/metrics/components/TargetConditionRow';
import TargetAvailabilityPanel from '@/app/(protected)/metrics/components/TargetAvailabilityPanel';
import TargetEstimatePanel from '@/app/(protected)/metrics/components/TargetEstimatePanel';
import TargetPreviewPanel from '@/app/(protected)/metrics/components/TargetPreviewPanel';
import {
  AgentField,
  passRuleValue,
  PassRuleFields,
  ReadFields,
  RefineRow,
} from '@/app/(protected)/metrics/components/TargetRefineFields';
import TargetSummaryText from '@/app/(protected)/metrics/components/TargetSummaryText';
import BookmarkAddOutlinedIcon from '@mui/icons-material/BookmarkAddOutlined';
import { useSavedTargets } from '@/hooks/useSavedTargets';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import type {
  SavedTarget,
  SavedTargetReference,
} from '@/utils/api-client/interfaces/saved-target';
import SaveTargetDrawer from '@/app/(protected)/metrics/components/SaveTargetDrawer';
import {
  SavedTargetFrameHeader,
  TargetDefinition,
  UseSavedTargetButton,
} from '@/app/(protected)/metrics/components/SavedTargetParts';
import { sectionEditButtonSx } from '@/components/common/SectionCardActions';

/** The draft's target in the API's words, and its pass rule said apart. */
export interface TargetSummary {
  target: string;
  /** "At least 90% of tool calls must pass."; null when judged once or already in `target`. */
  passRule: string | null;
}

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
  onSummaryChange?: (summary: TargetSummary | null) => void;
  /** The metric to estimate the cost of: a saved one or a draft. */
  estimateFor?: MetricEstimateSubject | null;
  /** A save's refusal of the target, shown on the condition it names. */
  saveError?: TargetApiError | null;
  /** Told when the preview refuses the target, and when it stops refusing it. */
  onTargetErrorChange?: (error: TargetApiError | null) => void;
  /**
   * Editing a saved target itself (its page): no pass rule, no saved targets
   * to pick or save, and the question asks what the target picks.
   */
  definitionOnly?: boolean;
  /** The saved target the stored metric follows, so it isn't counted as another user. */
  storedSavedTargetId?: string | null;
}

/** The last target switch, while its target is still chosen, so it can be undone. */
interface LastSwitch {
  previous: TargetDraft;
  on: string;
  removed: RemovedPart[];
}

/** The rows under Refine. */
const REFINE_ROW = {
  WHERE: 'where',
  WITHIN: 'within',
  READ: 'read',
  RULE: 'rule',
} as const;
type RefineRowKey = (typeof REFINE_ROW)[keyof typeof REFINE_ROW];

const NO_STRINGS: string[] = [];
const NO_TARGETS: MetricTarget[] = [];
const NO_READERS: ReaderChoice[] = [];
const NO_OPERATORS: ConditionOperatorChoice[] = [];
const NO_SPECIAL_FIELDS: SpecialFieldChoice[] = [];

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

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** "No recent span carries `app.tier`." for the keys no recent span holds. */
export function unknownKeysWarning(keys: string[]): string | null {
  if (!keys.length) return null;
  const quoted = keys.map(k => `\`${k}\``);
  const list =
    quoted.length === 1
      ? quoted[0]
      : `${quoted.slice(0, -1).join(', ')} or ${quoted[quoted.length - 1]}`;
  return `No recent span carries ${list}. Check the key against a trace, or send traces that carry it.`;
}

/**
 * The metric's Target: what it judges, chosen with segmented controls, then
 * a summary in the API's words that states the pass rule once. Refine holds
 * the conditions, the agent, what the metric reads and the pass rule. "Check
 * against recent traces" opens the matches and the estimate; nothing is read
 * for them before.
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
  definitionOnly = false,
  storedSavedTargetId = null,
}: MetricTargetBuilderProps) {
  const a11yId = React.useId();
  const { data: savedTargets } = useSavedTargets(!definitionOnly);
  const following = !definitionOnly && !!draft.savedTarget;
  const canCreate = useCan(Capability.Metric.CREATE);
  const { activeProject } = useActiveProject();
  const projectId = activeProject?.id
    ? String(activeProject.id)
    : readActiveProjectId();
  const { data: options } = useMetricTargetOptions();
  const operators = options?.operators ?? NO_OPERATORS;
  const specialFields = options?.special_fields ?? NO_SPECIAL_FIELDS;
  const readers = options?.readers ?? NO_READERS;
  const allTargets = options?.targets ?? choices;
  const { data: catalogue } = useSpanAttributeCatalogue(projectId);

  // The full registry, not the offered choices: a stored target no longer
  // offered keeps its fields.
  const registry = React.useMemo(
    () => [
      ...allTargets,
      ...choices.filter(c => !allTargets.some(t => t.on === c.on)),
    ],
    [allTargets, choices]
  );
  const perUnit = isPerUnitTarget(draft.on, registry);
  const perSpan = isPerSpanTarget(draft.on, registry);
  const isCustom = draft.on === METRIC_TARGET.SPAN;
  const unit = unitNoun(registry.find(c => c.on === draft.on));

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

  const [matchesOpen, setMatchesOpen] = React.useState(false);
  const availability = useTargetAvailability(
    projectId,
    matchesOpen ? asked : null
  );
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
  // Closed, the preview only words the target: the whole project, no estimate.
  const preview = useMetricTargetPreview(projectId, asked, {
    subject: matchesOpen ? (estimateFor ?? null) : null,
    endpointId: matchesOpen ? (endpointId ?? null) : null,
    ready: !matchesOpen || endpointId !== undefined || !projectId,
  });

  // The words come from the target itself, so they need no traces and no
  // endpoint; the preview is left to the counts. Without a project the editor
  // promises the summary once the metric is saved, so it asks for none.
  const words = useTargetWords(projectId ? asked : null);
  // Each segment's own target, so the one a click switches to is already worded
  // when it is picked. Preloaded together, in one request that reads nothing.
  const choiceTargets = React.useMemo(() => {
    if (!options || !projectId) return NO_TARGETS;
    return registry
      .filter(choice => choice.on !== draft.on)
      .map(choice => switchTarget(draft, choice.on, registry, operators).draft)
      .filter(next => !draftProblem(next, allTargets, operators))
      .map(next => targetFromDraft(next, allTargets, operators))
      .filter((target): target is MetricTarget => target !== null);
  }, [options, projectId, registry, draft, operators, allTargets]);
  usePreloadTargetWords(choiceTargets);
  // A saved summary has the pass rule in it, so then there is none apart.
  const savedWords: TargetSummary | null =
    matchesSaved && savedSummary
      ? { target: savedSummary, passRule: null }
      : null;
  const summary: TargetSummary | null = words.data
    ? {
        target: words.data.target_summary,
        passRule: words.data.pass_rule_summary ?? null,
      }
    : savedWords;
  const summaryKey = summary ? `${summary.target}|${summary.passRule}` : '';

  React.useEffect(() => {
    onSummaryChange?.(summary);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- summaryKey stands for summary
  }, [summaryKey, onSummaryChange]);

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
  const names = React.useMemo(
    () =>
      stepNames(catalogue, registry.find(c => c.on === draft.on)?.span_kind),
    [catalogue, registry, draft.on]
  );
  // Before the options arrive, special fields would read as unknown keys.
  const keysWarning =
    options && perUnit
      ? unknownKeysWarning(
          unknownAttributeKeys(draft, specialFields, catalogue)
        )
      : null;

  const [lastSwitch, setLastSwitch] = React.useState<LastSwitch | null>(null);
  // Any other edit ends the chance to undo the switch, so Undo never drops it.
  const update = (patch: Partial<TargetDraft>) => {
    setLastSwitch(null);
    onChange({ ...draft, ...patch });
  };
  const announce = useAnnounce();
  const choiceRef = React.useRef<HTMLDivElement>(null);
  const choose = (on: string) => {
    if (describing) {
      // Leaving Describe: the target is an ordinary pick, and the note no longer holds.
      setDescribing(false);
      setEditing(false);
      setReading(null);
      if (on === draft.on) {
        if (draft.note) onChange({ ...draft, note: '' });
        return;
      }
      switchTo(on, { ...draft, note: '' });
      return;
    }
    if (following) {
      // Another answer stops following the saved target, keeping its conditions.
      announce('The metric no longer follows the saved target.');
      setDetachedFrom(null);
      const kept = { ...draft, savedTarget: null };
      if (on === draft.on) onChange(kept);
      else switchTo(on, kept);
      return;
    }
    switchTo(on, draft);
  };

  // The saved target last detached, while Undo can still bring it back.
  const [detachedFrom, setDetachedFrom] =
    React.useState<SavedTargetReference | null>(null);
  const [saveOpen, setSaveOpen] = React.useState(false);
  const pickSavedTarget = (saved: SavedTarget) => {
    setLastSwitch(null);
    setDetachedFrom(null);
    setDescribing(false);
    setEditing(false);
    setReading(null);
    onChange(followSavedTarget(draft, saved, registry));
    announce(`The metric now follows the saved target ${saved.name}.`);
  };
  // Detach, Undo and saving each remove the button that had focus; focus moves
  // to the control that takes its place once it renders.
  const focusNext = React.useRef<'undo' | 'detach' | 'edit' | null>(null);
  const undoRef = React.useRef<HTMLButtonElement>(null);
  const detachRef = React.useRef<HTMLButtonElement>(null);
  const editRef = React.useRef<HTMLAnchorElement>(null);
  React.useEffect(() => {
    const next = focusNext.current;
    if (!next) return;
    focusNext.current = null;
    const el = { undo: undoRef, detach: detachRef, edit: editRef }[next]
      .current;
    el?.focus();
  }, [following, detachedFrom]);
  const detach = () => {
    if (!draft.savedTarget) return;
    focusNext.current = 'undo';
    setDetachedFrom(draft.savedTarget);
    onChange({ ...draft, savedTarget: null });
    announce(
      'Detached. The conditions are copied into this metric, and edits here change only it.'
    );
  };
  const undoDetach = () => {
    focusNext.current = 'detach';
    const saved = savedTargets.find(t => t.id === detachedFrom?.id);
    if (saved) onChange(followSavedTarget(draft, saved, registry));
    else if (detachedFrom) onChange({ ...draft, savedTarget: detachedFrom });
    setDetachedFrom(null);
    announce('The metric follows the saved target again.');
  };
  const followedTarget = following
    ? savedTargets.find(t => t.id === draft.savedTarget?.id)
    : undefined;
  // Metrics besides this one that use the followed target; unknown until listed.
  const otherMetrics = followedTarget
    ? followedTarget.metric_count -
      (storedSavedTargetId === followedTarget.id ? 1 : 0)
    : null;
  /** Switch the target, keeping what still applies and saying what goes. */
  const switchTo = (on: string, from: TargetDraft) => {
    if (on === from.on) return;
    const { draft: next, removed } = switchTarget(
      from,
      on,
      registry,
      operators
    );
    setLastSwitch(removed.length ? { previous: from, on, removed } : null);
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
    // The last pressed segment: the kind of step, when there is one.
    window.setTimeout(() => {
      const pressed = choiceRef.current?.querySelectorAll<HTMLElement>(
        '[aria-pressed="true"]'
      );
      if (pressed?.length) pressed[pressed.length - 1].focus();
    });
  };
  const switchNote = lastSwitch?.on === draft.on ? lastSwitch : null;

  /** Fill the controls from a reading's target; why not, for one this metric can't take. */
  const fillFromDescription = (
    result: MetricTargetDescription,
    description: string
  ): string | null => {
    const described = result.target;
    if (!described) return null;
    const offered = choices.find(c => c.on === described.on);
    if (!offered) {
      const label =
        registry.find(c => c.on === described.on)?.label ?? described.on;
      return `The description reads as "${label}", which this metric can't judge. Describe what it should judge, or build the target below.`;
    }
    setLastSwitch(null);
    const next = draftFromTarget(described, draft.on, description);
    // The description says what to judge, not how many must pass: keep the pass rule.
    const keepRule =
      isPerUnitTarget(next.on, registry) && isPerUnitTarget(draft.on, registry);
    onChange(
      keepRule
        ? {
            ...next,
            aggregate: draft.aggregate,
            minSharePercent: draft.minSharePercent,
            storedMinShare: draft.storedMinShare,
          }
        : next
    );
    const rows: RefineRowKey[] = [
      ...(next.conditions.length ? [REFINE_ROW.WHERE] : []),
      ...(next.within ? [REFINE_ROW.WITHIN] : []),
    ];
    if (rows.length) {
      setRefineOpen(true);
      setOpenRows(open => [...new Set([...open, ...rows])]);
    }
    setReading(result);
    setEditing(false);
    return null;
  };

  // Describe is the last choice. A target built from a description (a draft
  // with a note, such as a saved metric's) opens with it chosen, in its frame.
  const [describing, setDescribing] = React.useState(
    () => !!draft.note?.trim()
  );
  const [describeText, setDescribeText] = React.useState(draft.note ?? '');
  // The reading that built the target; a reopened metric has only its note.
  const [reading, setReading] = React.useState<MetricTargetDescription | null>(
    null
  );
  // Describe chosen with its field showing again ("Edit description").
  const [editing, setEditing] = React.useState(false);
  const framed = describing && !editing && !!draft.note?.trim();
  const startDescribing = () => {
    setDescribing(true);
    announce('Describe what to judge, then press Generate.');
  };
  const editDescription = () => {
    setEditing(true);
    announce('Edit the description, then press Generate.');
  };
  const [refineOpen, setRefineOpen] = React.useState(false);
  const [openRows, setOpenRows] = React.useState<RefineRowKey[]>([]);
  const toggleRow = (row: RefineRowKey) =>
    setOpenRows(rows =>
      rows.includes(row) ? rows.filter(r => r !== row) : [...rows, row]
    );
  // A row with something to fix opens, so its error is never hidden.
  const incomplete = draft.conditions.some(
    c => conditionFromDraft(c, operators) === null
  );
  const whereNeedsLook =
    !isCustom &&
    (typeof targetError?.condition === 'number' || (showErrors && incomplete));
  const ruleNeedsLook = showErrors && !!shareError;
  React.useEffect(() => {
    const rows: RefineRowKey[] = [
      ...(whereNeedsLook ? [REFINE_ROW.WHERE] : []),
      ...(ruleNeedsLook ? [REFINE_ROW.RULE] : []),
    ];
    if (!rows.length) return;
    setRefineOpen(true);
    setOpenRows(open => [...new Set([...open, ...rows])]);
  }, [whereNeedsLook, ruleNeedsLook]);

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

  const completeConditions = draft.conditions.filter(
    c => conditionFromDraft(c, operators) !== null
  ).length;
  const refined = refinedParts(draft, {
    perSpan,
    custom: isCustom,
    operators,
  });
  const previewBlocked = problem
    ? 'The preview runs once the target is complete.'
    : null;
  const noSummaryText =
    problem ??
    // With a project the words are read on their own, so this is reached only
    // when that reading failed.
    (projectId
      ? 'The summary could not be read.'
      : 'The summary appears once the metric is saved.');
  // A target no one has worded yet leaves a gap before its summary. A line the
  // shape of the summary holds the block still through the gap, rather than a
  // sentence the reader takes in and the summary then replaces.
  const summaryComing =
    !summary && !problem && !!projectId && (!options || words.pending);
  const summaryPlaceholder = (secondLine: boolean) =>
    summaryComing ? (
      <Box aria-busy="true" data-testid="target-summary-wait">
        <Typography variant="body1">
          <Skeleton width="60%" />
        </Typography>
        {secondLine && (
          <Typography variant="body2">
            <Skeleton width="45%" />
          </Typography>
        )}
      </Box>
    ) : (
      <Typography variant="body2" color="text.secondary">
        {noSummaryText}
      </Typography>
    );

  const conditionsEditor = (
    name: { label: string } | { labelledBy: string }
  ) => (
    <Box
      role="group"
      aria-label={'label' in name ? name.label : undefined}
      aria-labelledby={'labelledBy' in name ? name.labelledBy : undefined}
      sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}
    >
      {draft.conditions.length > 0 && <ConditionGridHeader />}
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
            targetError?.condition === i + 1 ? targetError.message : null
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
          variant="outlined"
          startIcon={<AddIcon />}
          sx={sectionEditButtonSx}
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
  );

  const summaryContent = () => {
    if (problem && showErrors) {
      return (
        <Typography variant="body2" color="error.main" role="alert">
          {problem}
        </Typography>
      );
    }
    if (targetError && targetError.condition === null) {
      return (
        <Typography variant="body2" color="error.main" role="alert">
          {targetError.message}
        </Typography>
      );
    }
    if (!summary) {
      // Per unit a second line follows the summary, so the gap has one too.
      return summaryPlaceholder(perUnit);
    }
    return (
      <>
        <Typography variant="body1">
          Judges <TargetSummaryText summary={summary.target} />.
          {perUnit &&
            !definitionOnly &&
            summary.passRule &&
            ` ${summary.passRule}`}
        </Typography>
        {perUnit && (
          <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
            A trace where it picks nothing is not applicable.
          </Typography>
        )}
      </>
    );
  };

  const customBlock = (
    <>
      {isCustom && (
        <Box data-testid="target-custom-conditions">
          <Typography
            id={`${a11yId}-custom`}
            variant="body2"
            sx={{ fontWeight: 'medium', mb: 1 }}
          >
            Judge each span where
          </Typography>
          {conditionsEditor({ labelledBy: `${a11yId}-custom` })}
        </Box>
      )}
    </>
  );
  const warningBlock = (
    <>
      {keysWarning && (
        <Alert severity="warning" data-testid="target-keys-warning">
          <TargetSummaryText summary={keysWarning} />
        </Alert>
      )}
    </>
  );
  const summaryBlock = (
    <>
      <Box
        data-testid="target-summary"
        sx={{
          p: 2,
          bgcolor: 'action.hover',
          borderRadius: BORDER_RADIUS.sm,
        }}
      >
        <Box
          sx={{
            display: 'flex',
            // On a phone the button goes under the sentence, not beside it.
            flexDirection: { xs: 'column', sm: 'row' },
            alignItems: 'flex-start',
            justifyContent: 'space-between',
            gap: { xs: 1, sm: 2 },
          }}
        >
          <Box sx={{ minWidth: 0 }}>{summaryContent()}</Box>
          {perUnit && (
            <Button
              size="small"
              startIcon={<TuneOutlinedIcon />}
              endIcon={refineOpen ? <ExpandLessIcon /> : <ExpandMoreIcon />}
              aria-expanded={refineOpen}
              aria-controls={refineOpen ? `${a11yId}-refine` : undefined}
              onClick={() => setRefineOpen(open => !open)}
              data-testid="target-refine-toggle"
              sx={{
                ...TARGET_BUTTON_SX,
                color: PRIMARY_ON_GREY,
                flexShrink: 0,
                mt: { sm: -0.5 },
                mr: { sm: -1 },
                ml: { xs: -0.5, sm: 0 },
              }}
            >
              {refined ? `Refine · ${refined}` : 'Refine'}
            </Button>
          )}
        </Box>
      </Box>

      {perUnit && (
        <Collapse in={refineOpen} unmountOnExit>
          <Box
            id={`${a11yId}-refine`}
            data-testid="target-refine"
            sx={{
              mt: 2,
              border: 1,
              borderColor: 'divider',
              borderRadius: BORDER_RADIUS.sm,
              overflow: 'hidden',
            }}
          >
            {!isCustom && (
              <RefineRow
                label={`Only ${unit.many} where…`}
                value={
                  completeConditions
                    ? plural(completeConditions, 'condition', 'conditions')
                    : 'No conditions'
                }
                open={openRows.includes(REFINE_ROW.WHERE)}
                onToggle={() => toggleRow(REFINE_ROW.WHERE)}
                data-testid="target-refine-where"
              >
                {conditionsEditor({ label: `Only ${unit.many} where` })}
              </RefineRow>
            )}
            {perSpan && (
              <RefineRow
                label="Inside agent"
                value={
                  draft.within.trim() ? (
                    <TargetSummaryText summary={`\`${draft.within.trim()}\``} />
                  ) : (
                    'Any agent'
                  )
                }
                open={openRows.includes(REFINE_ROW.WITHIN)}
                onToggle={() => toggleRow(REFINE_ROW.WITHIN)}
                data-testid="target-refine-within"
              >
                <AgentField
                  value={draft.within}
                  onChange={within => update({ within })}
                  endpointId={matchesOpen ? (endpointId ?? null) : null}
                  catalogueNames={agentNames}
                />
              </RefineRow>
            )}
            <RefineRow
              label="What the metric reads"
              value={
                draft.readInput.trim() || draft.readOutput.trim()
                  ? `${draft.readInput.trim() || 'its own input'} and ${draft.readOutput.trim() || 'its own output'}`
                  : 'Its own input and output'
              }
              open={openRows.includes(REFINE_ROW.READ)}
              onToggle={() => toggleRow(REFINE_ROW.READ)}
              data-testid="target-refine-read"
            >
              <ReadFields
                draft={draft}
                onChange={update}
                readers={readers}
                keys={readKeys}
                unitOne={unit.one}
                eventPrefix={options?.event_prefix ?? undefined}
              />
            </RefineRow>
            {/* A saved target has no pass rule: each metric keeps its own. */}
            {!definitionOnly && (
              <RefineRow
                label="Pass rule"
                value={passRuleValue(draft)}
                open={openRows.includes(REFINE_ROW.RULE)}
                onToggle={() => toggleRow(REFINE_ROW.RULE)}
                data-testid="target-refine-rule"
              >
                <PassRuleFields
                  draft={draft}
                  onChange={update}
                  unitMany={unit.many}
                  shareError={shareError}
                />
              </RefineRow>
            )}
          </Box>
        </Collapse>
      )}
    </>
  );
  const matchesBlock = (
    <>
      <Box
        sx={{
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'center',
          gap: 1.5,
          mt: 1.5,
        }}
      >
        <Button
          variant="outlined"
          size="small"
          startIcon={<ManageSearchIcon />}
          endIcon={matchesOpen ? <ExpandLessIcon /> : undefined}
          aria-expanded={matchesOpen}
          aria-controls={matchesOpen ? `${a11yId}-matches` : undefined}
          onClick={() => setMatchesOpen(open => !open)}
          data-testid="target-matches-toggle"
          sx={TARGET_BUTTON_SX}
        >
          {matchesOpen ? 'Hide recent traces' : 'Check against recent traces'}
        </Button>
        {!matchesOpen && (
          <Typography variant="body2" color="text.secondary">
            See what it picks in the last {TARGET_PREVIEW_TRACES} traces
            {estimateFor ? ', and what judging them costs' : ''}.
          </Typography>
        )}
        {!definitionOnly && !following && (
          <Button
            size="small"
            startIcon={<BookmarkAddOutlinedIcon />}
            onClick={() => setSaveOpen(true)}
            disabled={!asked || !canCreate}
            data-testid="target-save-as"
            sx={{ ...TARGET_BUTTON_SX, ml: 'auto' }}
          >
            Save as a target…
          </Button>
        )}
      </Box>
      <Collapse in={matchesOpen} unmountOnExit>
        <Box
          id={`${a11yId}-matches`}
          data-testid="target-matches"
          sx={{
            display: 'grid',
            gridTemplateColumns: {
              xs: '1fr',
              md: 'minmax(0, 3fr) minmax(0, 2fr)',
            },
            gap: 2,
            mt: 2,
            alignItems: 'start',
          }}
        >
          <TargetPreviewPanel
            preview={preview.data}
            stale={preview.targetStale}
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
          <Box
            sx={{
              display: 'flex',
              flexDirection: 'column',
              gap: 2,
              minWidth: 0,
            }}
          >
            {estimateFor && projectId && (
              <TargetEstimatePanel
                // Another target's figures are never shown beside this one's preview.
                estimate={
                  preview.targetStale ? undefined : preview.data?.estimate
                }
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
      </Collapse>
    </>
  );
  // Changes inside the frame keep Describe chosen, and the note with it.
  const chooseInFrame = (on: string) => switchTo(on, draft);

  // Following a saved target: its definition read-only, the metric's pass rule
  // editable, in a frame like Describe's.
  const savedFrame = draft.savedTarget && (
    <Box
      component="section"
      aria-label={`Saved target ${draft.savedTarget.name}`}
      data-testid="saved-target-frame"
      sx={{
        border: theme =>
          `${theme.spacing(0.1875)} solid ${theme.palette.primary.main}`,
        borderRadius: 1,
        overflow: 'hidden',
      }}
    >
      <SavedTargetFrameHeader
        name={draft.savedTarget.name}
        id={String(draft.savedTarget.id)}
        otherMetrics={otherMetrics}
        onDetach={detach}
        detachRef={detachRef}
        editRef={editRef}
      />
      <Box sx={{ p: 2, display: 'flex', flexDirection: 'column', gap: 2 }}>
        <Box
          sx={{ p: 2, bgcolor: 'action.hover', borderRadius: BORDER_RADIUS.sm }}
          data-testid="target-summary"
        >
          {/* The saved target's own words until the preview has read the draft. */}
          {summary || followedTarget?.target_summary ? (
            <Typography variant="body1">
              Judges{' '}
              <TargetSummaryText
                summary={
                  summary?.target ?? followedTarget?.target_summary ?? ''
                }
              />
              .
            </Typography>
          ) : (
            // The "not applicable" line below stands whatever the summary says.
            summaryPlaceholder(false)
          )}
          {perUnit && (
            <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
              A trace where it picks nothing is not applicable.
            </Typography>
          )}
        </Box>
        <TargetDefinition draft={draft} registry={registry} />
        {perUnit && (
          <Box>
            <Typography variant="body2" sx={{ fontWeight: 'medium', mb: 1 }}>
              Pass rule for this metric
            </Typography>
            <PassRuleFields
              draft={draft}
              onChange={update}
              unitMany={unit.many}
              shareError={shareError}
            />
          </Box>
        )}
      </Box>
    </Box>
  );
  const detachNote = detachedFrom && !following && (
    // Announced through the live announcer, so not a live region.
    <Alert
      severity="info"
      role="note"
      data-testid="target-detached-note"
      sx={{ mt: 1.5 }}
      action={
        <Button
          ref={undoRef}
          color="inherit"
          size="small"
          onClick={undoDetach}
          sx={TARGET_BUTTON_SX}
        >
          Undo
        </Button>
      }
    >
      Detached from “{detachedFrom.name}”. Its conditions are copied here;
      changes to it no longer reach this metric.
    </Alert>
  );
  const saveDrawer = !definitionOnly && (
    <SaveTargetDrawer
      open={saveOpen}
      onClose={() => setSaveOpen(false)}
      target={asked}
      summary={summary?.target ?? null}
      suggestedName={words.data?.suggested_name ?? null}
      description={draft.note?.trim() || null}
      onSaved={saved => {
        focusNext.current = 'edit';
        setDetachedFrom(null);
        setDescribing(false);
        setEditing(false);
        setReading(null);
        onChange({
          ...draft,
          note: '',
          savedTarget: { id: saved.id, name: saved.name },
        });
      }}
    />
  );

  return (
    <Box
      data-testid="metric-target-builder"
      sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}
    >
      <TargetChoiceField
        ref={choiceRef}
        choices={choices}
        registry={registry}
        value={draft.on}
        onChoose={choose}
        name={draft.name}
        moreNames={draft.moreNames}
        onNamesChange={names => update(withNames(names))}
        names={names}
        describing={describing}
        onDescribe={startDescribing}
        following={following}
        question={definitionOnly ? 'What should this target pick?' : undefined}
        savedTargetButton={
          !definitionOnly && (
            <UseSavedTargetButton
              targets={savedTargets}
              onPick={pickSavedTarget}
              offered={choices.map(c => String(c.on))}
              followingId={
                draft.savedTarget ? String(draft.savedTarget.id) : null
              }
            />
          )
        }
        frame={
          framed
            ? {
                header: (
                  <DescribeFrameHeader
                    description={draft.note?.trim() ?? ''}
                    result={reading}
                    onEdit={editDescription}
                  />
                ),
                body: (
                  <>
                    {customBlock}
                    {warningBlock}
                    <Box>{summaryBlock}</Box>
                  </>
                ),
                onChoose: chooseInFrame,
              }
            : undefined
        }
      >
        {describing && !framed ? (
          <Box
            data-testid="target-describe-panel"
            sx={{
              mt: 1.5,
              p: 2,
              border: 1,
              borderColor: 'divider',
              borderRadius: BORDER_RADIUS.sm,
            }}
          >
            <TargetDescribeField
              projectId={projectId}
              text={describeText}
              onTextChange={setDescribeText}
              onTarget={fillFromDescription}
              noTraces={
                catalogue !== undefined && catalogue.sampled_spans === 0
              }
              focusOnMount
            />
          </Box>
        ) : (
          !describing &&
          draft.note?.trim() && (
            <Typography
              variant="body2"
              color="text.secondary"
              sx={{ mt: 1 }}
              data-testid="target-describe-note"
            >
              Described as “{draft.note.trim()}”
            </Typography>
          )
        )}
        {switchNote && (
          // Announced through the live announcer when it appears, so not a live region.
          <Alert
            severity="info"
            role="note"
            data-testid="target-switch-note"
            sx={{ mt: 1.5 }}
            action={
              <Button
                color="inherit"
                size="small"
                onClick={undoSwitch}
                sx={TARGET_BUTTON_SX}
              >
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
        {detachNote}
      </TargetChoiceField>

      {following && (
        <Box>
          {savedFrame}
          {matchesBlock}
        </Box>
      )}
      {!describing && !following && (
        <>
          {customBlock}
          {warningBlock}
          <Box>
            {summaryBlock}
            {matchesBlock}
          </Box>
        </>
      )}
      {framed && matchesBlock}
      {saveDrawer}
    </Box>
  );
}
