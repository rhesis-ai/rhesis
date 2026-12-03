'use client';

import * as React from 'react';
import {
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from '@mui/material';
import MetricTargetBuilder from '@/app/(protected)/metrics/components/MetricTargetBuilder';
import RuleFields from '@/app/(protected)/metrics/components/RuleFields';
import { useMetricTargetOptions } from '@/hooks/useLookups';
import type {
  ConditionOperatorChoice,
  MetricTarget,
  MetricTargetChoice,
} from '@/utils/api-client/interfaces/metric';
import type { TestMetric } from '@/utils/api-client/interfaces/test-spec';
import {
  draftFromTarget,
  targetFromDraft,
  type TargetDraft,
} from '@/utils/metric-target-draft';
import {
  type RuleDraft,
  initialRuleDraft,
  isRuleClass,
  ruleConfig,
  ruleDraftError,
  ruleDraftFromConfig,
  ruleTargetChoices,
} from '@/utils/metric-rules';
import { offeredTargetsWithCustom } from '@/utils/metric-targets';
import { METRIC_COPY } from './strings';

/** The judge a test metric is built from when it isn't a rule. */
const TEST_JUDGE = {
  CLASS_NAME: 'NumericJudge',
  BACKEND: 'rhesis',
  SCORE_TYPE: 'numeric',
  MIN_SCORE: 0,
  MAX_SCORE: 1,
  THRESHOLD: 0.5,
} as const;

const KIND = { JUDGE: 'judge', RULE: 'rule' } as const;
type Kind = (typeof KIND)[keyof typeof KIND];

const NO_TARGETS: MetricTargetChoice[] = [];
const NO_OPERATORS: ConditionOperatorChoice[] = [];

interface MetricDraft {
  kind: Kind;
  name: string;
  prompt: string;
  threshold: string;
  rule: RuleDraft;
  target: TargetDraft;
}

function metricDraft(
  metric: TestMetric | null,
  target: MetricTarget
): MetricDraft {
  const rule = isRuleClass(metric?.class_name);
  return {
    kind: rule ? KIND.RULE : KIND.JUDGE,
    name: metric?.name ?? '',
    prompt: metric?.evaluation_prompt ?? '',
    threshold: String(metric?.threshold ?? TEST_JUDGE.THRESHOLD),
    rule: rule
      ? ruleDraftFromConfig(metric?.class_name, metric?.parameters)
      : initialRuleDraft,
    target: draftFromTarget(metric?.target ?? target, target.on),
  };
}

interface TestMetricDialogProps {
  open: boolean;
  /** The metric being edited, or null to add one. */
  metric: TestMetric | null;
  /** Where a new metric points: the turn it was added from, or the conversation. */
  defaultTarget: MetricTarget;
  /** The other metrics' names on this test, which this one can't take. */
  takenNames: string[];
  onClose: () => void;
  onSave: (metric: TestMetric) => void;
}

/** Adds or edits one of a test's own metrics: a judge or a rule, and its target. */
export default function TestMetricDialog({
  open,
  metric,
  defaultTarget,
  takenNames,
  onClose,
  onSave,
}: TestMetricDialogProps) {
  const titleId = React.useId();
  const { data: options } = useMetricTargetOptions(open);
  const allTargets = options?.targets ?? NO_TARGETS;
  const operators = options?.operators ?? NO_OPERATORS;
  // Mounted per opening, so the draft starts from the metric each time.
  const [draft, setDraft] = React.useState(() =>
    metricDraft(metric, defaultTarget)
  );
  const [showErrors, setShowErrors] = React.useState(false);

  const isRule = draft.kind === KIND.RULE;
  const choices = React.useMemo(
    () =>
      offeredTargetsWithCustom(
        isRule
          ? ruleTargetChoices(draft.rule.ruleClass, allTargets)
          : allTargets
      ),
    [isRule, draft.rule.ruleClass, allTargets]
  );
  const spanKinds = React.useMemo(
    () => allTargets.filter(choice => choice.per_span),
    [allTargets]
  );

  const name = draft.name.trim();
  const nameError = !name
    ? METRIC_COPY.NAME_REQUIRED
    : takenNames.some(taken => taken.toLowerCase() === name.toLowerCase())
      ? METRIC_COPY.NAME_TAKEN
      : null;
  const promptError =
    !isRule && !draft.prompt.trim() ? METRIC_COPY.PROMPT_REQUIRED : null;
  const ruleError = isRule ? ruleDraftError(draft.rule) : null;
  const storedKind = metric ? metricDraft(metric, defaultTarget).kind : null;
  // A judge of another class (categorical, say) keeps its own scoring; only its prompt is edited here.
  const ownJudge =
    !!metric &&
    !isRule &&
    storedKind === KIND.JUDGE &&
    metric.class_name !== TEST_JUDGE.CLASS_NAME;
  const threshold = Number(draft.threshold);
  const thresholdError =
    !isRule &&
    !ownJudge &&
    (draft.threshold.trim() === '' ||
      Number.isNaN(threshold) ||
      threshold < TEST_JUDGE.MIN_SCORE ||
      threshold > TEST_JUDGE.MAX_SCORE)
      ? METRIC_COPY.THRESHOLD_RANGE
      : null;

  const handleSave = () => {
    if (nameError || promptError || ruleError || thresholdError) {
      setShowErrors(true);
      return;
    }
    // Editing keeps the settings this form doesn't show; switching kind starts over.
    const kept = metric && storedKind === draft.kind ? metric : null;
    const base = {
      ...kept,
      id: metric?.id ?? crypto.randomUUID(),
      name,
      backend: kept?.backend ?? TEST_JUDGE.BACKEND,
      target: targetFromDraft(draft.target, allTargets, operators),
    };
    if (isRule) {
      onSave({
        ...base,
        class_name: draft.rule.ruleClass,
        parameters: ruleConfig(draft.rule),
      });
    } else if (ownJudge && kept) {
      onSave({
        ...base,
        class_name: kept.class_name,
        evaluation_prompt: draft.prompt.trim(),
      });
    } else {
      onSave({
        ...base,
        class_name: TEST_JUDGE.CLASS_NAME,
        score_type: TEST_JUDGE.SCORE_TYPE,
        min_score: TEST_JUDGE.MIN_SCORE,
        max_score: TEST_JUDGE.MAX_SCORE,
        threshold,
        evaluation_prompt: draft.prompt.trim(),
      });
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      maxWidth="md"
      fullWidth
      aria-labelledby={titleId}
    >
      <DialogTitle id={titleId}>
        {metric ? METRIC_COPY.EDIT_TITLE : METRIC_COPY.ADD_TITLE}
      </DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
        <TextField
          label={METRIC_COPY.NAME}
          value={draft.name}
          onChange={e => setDraft({ ...draft, name: e.target.value })}
          error={showErrors && !!nameError}
          helperText={(showErrors && nameError) || METRIC_COPY.NAME_HINT}
          sx={{ mt: 1 }}
          required
        />
        <Box>
          <Typography variant="subtitle2" component="p" sx={{ mb: 1 }}>
            {METRIC_COPY.KIND}
          </Typography>
          <ToggleButtonGroup
            exclusive
            size="small"
            value={draft.kind}
            aria-label={METRIC_COPY.KIND}
            onChange={(_e, kind: Kind | null) =>
              kind && setDraft({ ...draft, kind })
            }
          >
            <ToggleButton value={KIND.JUDGE}>{METRIC_COPY.JUDGE}</ToggleButton>
            <ToggleButton value={KIND.RULE}>{METRIC_COPY.RULE}</ToggleButton>
          </ToggleButtonGroup>
        </Box>
        {isRule ? (
          <RuleFields
            draft={draft.rule}
            onChange={rule => setDraft({ ...draft, rule })}
            spanKinds={spanKinds}
            showErrors={showErrors}
            allowClassChoice
          />
        ) : (
          <>
            <TextField
              label={METRIC_COPY.PROMPT}
              value={draft.prompt}
              onChange={e => setDraft({ ...draft, prompt: e.target.value })}
              error={showErrors && !!promptError}
              helperText={
                (showErrors && promptError) || METRIC_COPY.PROMPT_HINT
              }
              multiline
              minRows={3}
              required
            />
            {!ownJudge && (
              <TextField
                label={METRIC_COPY.THRESHOLD}
                type="number"
                value={draft.threshold}
                onChange={e =>
                  setDraft({ ...draft, threshold: e.target.value })
                }
                error={showErrors && !!thresholdError}
                helperText={showErrors ? thresholdError : undefined}
                slotProps={{
                  htmlInput: {
                    min: TEST_JUDGE.MIN_SCORE,
                    max: TEST_JUDGE.MAX_SCORE,
                    step: 0.1,
                  },
                }}
              />
            )}
          </>
        )}
        {choices.length > 0 && (
          <Box>
            <Typography variant="subtitle2" component="p" sx={{ mb: 1 }}>
              {METRIC_COPY.TARGET}
            </Typography>
            <MetricTargetBuilder
              choices={choices}
              value={draft.target}
              onChange={target => setDraft({ ...draft, target })}
              showErrors={showErrors}
            />
          </Box>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>{METRIC_COPY.CANCEL}</Button>
        <Button variant="contained" onClick={handleSave}>
          {METRIC_COPY.SAVE}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
