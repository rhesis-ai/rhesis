'use client';

/* eslint-disable react/no-array-index-key -- evaluation steps are plain strings without stable IDs */

import * as React from 'react';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import IconButton from '@mui/material/IconButton';
import TextField from '@mui/material/TextField';
import Typography from '@mui/material/Typography';
import AddIcon from '@mui/icons-material/Add';
import DeleteIcon from '@mui/icons-material/Delete';
import { useNotifications } from '@/components/common/NotificationContext';
import { SCORE_TYPES, type ScoreTypeValue } from '@/constants/score-types';
import MetricTargetBuilder, {
  type TargetSummary,
} from '@/app/(protected)/metrics/components/MetricTargetBuilder';
import JudgeInputField from '@/app/(protected)/metrics/components/JudgeInputField';
import ReferenceAnswerField from '@/app/(protected)/metrics/components/ReferenceAnswerField';
import RuleFields from '@/app/(protected)/metrics/components/RuleFields';
import JudgeModelSelect from '@/app/(protected)/metrics/components/authoring/JudgeModelSelect';
import ScoreFields from '@/app/(protected)/metrics/components/authoring/ScoreFields';
import type { MetricTargetChoice } from '@/utils/api-client/interfaces/metric';
import type { Model } from '@/utils/api-client/interfaces/model';
import type { TargetApiError } from '@/utils/error-utils';
import { estimateSubjectForForm } from '@/utils/metric-estimate-draft';
import {
  isFormJudgeClass,
  metricTargetChoices,
  type MetricForm,
} from '@/utils/metric-form';
import { MODEL_COPY } from '@/app/(protected)/metrics/components/authoring/strings';
import type { RuleDraft } from '@/utils/metric-rules';
import { draftFromTarget } from '@/utils/metric-target-draft';
import { fitsReferenceAnswer, METRIC_TARGET } from '@/utils/metric-targets';
import { canJudgeScoreType } from '@/utils/model-capabilities';

interface MetricAuthoringFieldsProps {
  value: MetricForm;
  onChange: React.Dispatch<React.SetStateAction<MetricForm>>;
  isRule: boolean;
  models: Model[];
  isLoadingModels?: boolean;
  showErrors: boolean;
  /** The backend type the cost estimate prices the metric under. */
  backendType: string;
  /** The registry's targets, before a rule narrows them. */
  allTargets: MetricTargetChoice[];
  /** A stored judge's class; one that sets its own scoring and input hides those fields. */
  judgeClass?: string | null;
  /** The name's problem, when the caller has rules of its own (a name taken on the test). */
  nameError?: string | null;
  nameHelperText?: string;
  /** Under the description, such as the project's tags. */
  generalExtra?: React.ReactNode;
  onTargetSummaryChange?: (summary: TargetSummary | null) => void;
  /** A save's refusal of the target, shown on the condition it names. */
  targetSaveError?: TargetApiError | null;
  /** Told when the target is edited, so a save's refusal can be cleared. */
  onTargetEdit?: () => void;
  onTargetErrorChange?: (error: TargetApiError | null) => void;
}

const DEFAULT_NAME_HINT =
  'Your custom metric name is simply for identification purposes only. It must not be one of the built-in metric names, and cannot already be taken by another custom metric.';

function SectionTitle({
  children,
  mb = 2,
}: {
  children: React.ReactNode;
  mb?: number;
}) {
  return (
    <Typography variant="h6" sx={{ mb, color: 'primary.main' }}>
      {children}
    </Typography>
  );
}

function EvaluationStepsField({
  steps,
  onChange,
}: {
  steps: string[];
  onChange: (steps: string[]) => void;
}) {
  return (
    <>
      <Typography variant="subtitle2" sx={{ mb: 1 }}>
        Evaluation Steps
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        Break down the evaluation process into clear, sequential steps. Each
        step should be specific and actionable.
      </Typography>
      {steps.map((step, index) => (
        <Box key={index} sx={{ display: 'flex', gap: 1, mb: 2 }}>
          <TextField
            fullWidth
            multiline
            rows={2}
            label={`Step ${index + 1}`}
            placeholder="Describe this evaluation step..."
            value={step}
            onChange={e =>
              onChange(steps.map((s, i) => (i === index ? e.target.value : s)))
            }
          />
          <IconButton
            aria-label={`Remove step ${index + 1}`}
            onClick={() => onChange(steps.filter((_, i) => i !== index))}
            disabled={steps.length === 1}
            sx={{ mt: 1 }}
            color="error"
          >
            <DeleteIcon />
          </IconButton>
        </Box>
      ))}
      <Button
        startIcon={<AddIcon />}
        onClick={() => onChange([...steps, ''])}
        sx={{ mb: 3 }}
      >
        Add Step
      </Button>
    </>
  );
}

/**
 * The parts a metric is written with: name and description, then a rule or a judge
 * (model, criteria, scoring, what it reads), and its target. The project's new-metric
 * form and a test's own metrics both render it, and save the result their own way.
 */
export default function MetricAuthoringFields({
  value,
  onChange,
  isRule,
  models,
  isLoadingModels = false,
  showErrors,
  backendType,
  allTargets,
  judgeClass,
  nameError,
  nameHelperText = DEFAULT_NAME_HINT,
  generalExtra,
  onTargetSummaryChange,
  targetSaveError,
  onTargetEdit,
  onTargetErrorChange,
}: MetricAuthoringFieldsProps) {
  const notifications = useNotifications();
  const patch = (fields: Partial<MetricForm>) =>
    onChange(prev => ({ ...prev, ...fields }));

  const targetChoices = React.useMemo(
    () =>
      metricTargetChoices(
        isRule,
        value.rule,
        allTargets,
        value.ground_truth_required
      ),
    [isRule, value.rule, allTargets, value.ground_truth_required]
  );
  const spanKinds = React.useMemo(
    () => allTargets.filter(choice => choice.per_span),
    [allTargets]
  );
  const estimateFor = React.useMemo(
    () =>
      estimateSubjectForForm(
        value,
        backendType,
        isRule ? value.rule.ruleClass : null
      ),
    [value, backendType, isRule]
  );

  const nameProblem =
    nameError !== undefined
      ? nameError
      : value.name.trim()
        ? null
        : 'Name is required';
  const promptMissing = !value.evaluation_prompt.trim();
  const wholeJudge = isFormJudgeClass(judgeClass);
  // A decision model (Jev) judges categorical only.
  const modelCantJudge = (modelId: string, scoreType: ScoreTypeValue) => {
    const model = models.find(m => m.id === modelId);
    return model && !canJudgeScoreType(model, scoreType) ? model : null;
  };

  const handleRuleChange = (rule: RuleDraft) =>
    onChange(prev => {
      const choices = metricTargetChoices(true, rule, allTargets);
      // A target the new kind of rule can't take falls back to each turn.
      const target =
        choices.length === 0 || choices.some(c => c.on === prev.target.on)
          ? prev.target
          : draftFromTarget(null, METRIC_TARGET.TURN);
      return { ...prev, rule, target };
    });

  // Picking such a model moves the score type to categorical...
  const handleModelChange = (modelId: string) => {
    const model = wholeJudge && modelCantJudge(modelId, value.score_type);
    patch({
      model_id: modelId,
      ...(model && { score_type: SCORE_TYPES.CATEGORICAL }),
    });
    if (model) {
      notifications.show(MODEL_COPY.SCORE_TYPE_MOVED(model.name), {
        severity: 'info',
      });
    }
  };

  // ...and moving the score type away from categorical drops it.
  const handleScoreTypeChange = (scoreType: ScoreTypeValue) => {
    const model = modelCantJudge(value.model_id, scoreType);
    patch({ score_type: scoreType, ...(model && { model_id: '' }) });
    if (model) {
      notifications.show(MODEL_COPY.MODEL_DROPPED(model.name), {
        severity: 'info',
      });
    }
  };

  const targetSection = targetChoices.length > 0 && (
    <Box sx={{ mt: 5 }} data-testid="target-section">
      <SectionTitle>Target</SectionTitle>
      <MetricTargetBuilder
        choices={targetChoices}
        value={value.target}
        onChange={target => {
          onTargetEdit?.();
          patch({ target });
        }}
        showErrors={showErrors}
        onSummaryChange={onTargetSummaryChange}
        estimateFor={estimateFor}
        saveError={targetSaveError}
        onTargetErrorChange={onTargetErrorChange}
      />
    </Box>
  );

  return (
    <>
      <Box sx={{ mb: 5 }}>
        <SectionTitle>General Information</SectionTitle>
        <TextField
          fullWidth
          required
          label="Name"
          placeholder="e.g. Helpfulness"
          value={value.name}
          onChange={e => patch({ name: e.target.value })}
          error={showErrors && !!nameProblem}
          helperText={(showErrors && nameProblem) || nameHelperText}
          sx={{ mb: 3 }}
        />
        <TextField
          fullWidth
          multiline
          rows={3}
          label="Description"
          value={value.description}
          onChange={e => patch({ description: e.target.value })}
          helperText="Provide a clear description of what this metric evaluates and its purpose."
          sx={generalExtra ? { mb: 3 } : undefined}
        />
        {generalExtra}
      </Box>

      {isRule ? (
        <Box>
          <SectionTitle mb={1}>Rule</SectionTitle>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 3 }}>
            A rule checks a value in the trace, or the output against the
            expected response, with no model. It passes or fails, and is not
            applicable when the trace doesn&apos;t have the value.
          </Typography>
          <Box sx={{ mb: 4 }}>
            <RuleFields
              draft={value.rule}
              onChange={handleRuleChange}
              spanKinds={spanKinds}
              showErrors={showErrors}
              allowClassChoice
            />
          </Box>
          {targetSection}
        </Box>
      ) : (
        <>
          <Box sx={{ mb: 5 }}>
            <SectionTitle>Evaluation Process</SectionTitle>
            <Box sx={{ mb: 3 }}>
              <JudgeModelSelect
                label="Evaluation Model"
                value={value.model_id}
                onChange={handleModelChange}
                models={models}
                isLoading={isLoadingModels}
              />
            </Box>
            <TextField
              fullWidth
              required
              multiline
              rows={3}
              label="Evaluation Prompt"
              value={value.evaluation_prompt}
              onChange={e => patch({ evaluation_prompt: e.target.value })}
              error={showErrors && promptMissing}
              helperText={
                showErrors && promptMissing
                  ? 'Evaluation prompt is required'
                  : 'The main prompt that will guide the evaluation process. This should clearly state what needs to be evaluated.'
              }
              sx={{ mb: 3 }}
            />
            <EvaluationStepsField
              steps={value.evaluation_steps}
              onChange={evaluation_steps => patch({ evaluation_steps })}
            />
            <TextField
              fullWidth
              multiline
              rows={3}
              label="Reasoning Instructions"
              value={value.reasoning}
              onChange={e => patch({ reasoning: e.target.value })}
              helperText="Provide detailed instructions on how the evaluation should be reasoned about. Include key aspects that should be considered during the evaluation process."
              sx={{ mb: 3 }}
            />
          </Box>

          {wholeJudge && (
            <Box>
              <SectionTitle>Result Configuration</SectionTitle>
              <ScoreFields
                value={value}
                onChange={patch}
                onScoreTypeChange={handleScoreTypeChange}
                showErrors={showErrors}
              />
            </Box>
          )}

          {targetSection}

          <Box sx={{ mt: 5 }} data-testid="judge-section">
            <SectionTitle>Judge</SectionTitle>
            {wholeJudge && (
              <JudgeInputField
                value={value.judge_input}
                onChange={judge_input => patch({ judge_input })}
              />
            )}
            {wholeJudge && (
              <Box sx={{ mt: 3 }}>
                <ReferenceAnswerField
                  value={value.ground_truth_required}
                  targetFits={fitsReferenceAnswer(value.target.on)}
                  onChange={ground_truth_required =>
                    patch({ ground_truth_required })
                  }
                />
              </Box>
            )}
            <TextField
              sx={{ mt: 3 }}
              fullWidth
              label="Result explanation"
              multiline
              rows={3}
              value={value.explanation}
              onChange={e => patch({ explanation: e.target.value })}
              helperText="Provide instructions on how to explain the reasoning behind the score. This helps users understand why a particular score was given."
            />
          </Box>
        </>
      )}
    </>
  );
}
