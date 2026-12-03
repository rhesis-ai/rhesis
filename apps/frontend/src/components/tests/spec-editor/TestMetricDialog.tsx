'use client';

import * as React from 'react';
import {
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from '@mui/material';
import MetricAuthoringFields from '@/app/(protected)/metrics/components/authoring/MetricAuthoringFields';
import { useMetricTargetOptions } from '@/hooks/useLookups';
import { useModels } from '@/hooks/useModels';
import type {
  ConditionOperatorChoice,
  MetricTarget,
  MetricTargetChoice,
} from '@/utils/api-client/interfaces/metric';
import type { Model } from '@/utils/api-client/interfaces/model';
import type { TestMetric } from '@/utils/api-client/interfaces/test-spec';
import type { TargetApiError } from '@/utils/error-utils';
import {
  isFormJudgeClass,
  metricFormFromTestMetric,
  metricFormValid,
  testMetricFromForm,
  TEST_METRIC_BACKEND,
} from '@/utils/metric-form';
import { METRIC_COPY } from './strings';

const KIND = { JUDGE: 'judge', RULE: 'rule' } as const;
type Kind = (typeof KIND)[keyof typeof KIND];

const NO_TARGETS: MetricTargetChoice[] = [];
const NO_OPERATORS: ConditionOperatorChoice[] = [];
const NO_MODELS: Model[] = [];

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

/**
 * Adds or edits one of a test's own metrics with the fields a project metric is written
 * with, minus what only a project metric has (tags, requirements, owner). It saves into
 * the test, not the metrics API.
 */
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
  const { data: models = NO_MODELS, isPending: modelsPending } =
    useModels(open);
  // Mounted per opening, so the fields start from the metric each time.
  const [initial] = React.useState(() =>
    metricFormFromTestMetric(metric, defaultTarget)
  );
  const [form, setForm] = React.useState(initial.form);
  const [kind, setKind] = React.useState<Kind>(
    initial.isRule ? KIND.RULE : KIND.JUDGE
  );
  const [targetRefusal, setTargetRefusal] =
    React.useState<TargetApiError | null>(null);
  const [showErrors, setShowErrors] = React.useState(false);
  const isRule = kind === KIND.RULE;
  // A stored judge of its own class keeps its scoring; the fields don't show it.
  const judgeClass = !isRule && !initial.isRule ? metric?.class_name : null;
  const fixedScoring = !isFormJudgeClass(judgeClass);

  const name = form.name.trim();
  const nameError = !name
    ? METRIC_COPY.NAME_REQUIRED
    : takenNames.some(taken => taken.toLowerCase() === name.toLowerCase())
      ? METRIC_COPY.NAME_TAKEN
      : null;

  const handleSave = () => {
    if (
      nameError ||
      targetRefusal ||
      !metricFormValid(form, isRule, allTargets, operators, fixedScoring)
    ) {
      setShowErrors(true);
      return;
    }
    onSave(testMetricFromForm(form, isRule, metric, allTargets, operators));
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
      <DialogContent>
        <Box sx={{ mt: 1, mb: 4 }}>
          <Typography variant="subtitle2" component="p" sx={{ mb: 1 }}>
            {METRIC_COPY.KIND}
          </Typography>
          <ToggleButtonGroup
            exclusive
            size="small"
            value={kind}
            aria-label={METRIC_COPY.KIND}
            onChange={(_e, next: Kind | null) => next && setKind(next)}
          >
            <ToggleButton value={KIND.JUDGE}>{METRIC_COPY.JUDGE}</ToggleButton>
            <ToggleButton value={KIND.RULE}>{METRIC_COPY.RULE}</ToggleButton>
          </ToggleButtonGroup>
        </Box>
        <MetricAuthoringFields
          value={form}
          onChange={setForm}
          isRule={isRule}
          models={models}
          isLoadingModels={modelsPending}
          showErrors={showErrors}
          backendType={TEST_METRIC_BACKEND}
          allTargets={allTargets}
          judgeClass={judgeClass}
          nameError={nameError}
          nameHelperText={METRIC_COPY.NAME_HINT}
          onTargetErrorChange={setTargetRefusal}
        />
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
