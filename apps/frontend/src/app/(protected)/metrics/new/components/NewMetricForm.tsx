'use client';

/* eslint-disable react/no-array-index-key -- evaluation steps are plain strings without stable IDs */

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { PageLayout } from '@/components/layout/PageLayout';
import Box from '@mui/material/Box';
import Paper from '@mui/material/Paper';
import Typography from '@mui/material/Typography';
import Button from '@mui/material/Button';
import Chip from '@mui/material/Chip';
import { useTheme } from '@mui/material/styles';
import ArrowBackIcon from '@mui/icons-material/ArrowBack';
import { useNotifications } from '@/components/common/NotificationContext';
import Stepper from '@mui/material/Stepper';
import Step from '@mui/material/Step';
import StepLabel from '@mui/material/StepLabel';
import BaseTag from '@/components/common/BaseTag';
import { useSession } from 'next-auth/react';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type {
  ConditionOperatorChoice,
  MetricCreate,
  MetricTargetChoice,
} from '@/utils/api-client/interfaces/metric';
import type { UUID } from 'crypto';
import { Model } from '@/utils/api-client/interfaces/model';
import CircularProgress from '@mui/material/CircularProgress';
import { EntityType } from '@/utils/api-client/interfaces/tag';
import { SCORE_TYPES } from '@/constants/score-types';
import { DEFAULT_MODEL_LABEL } from '@/constants/model-types';
import { useMetricTargetOptions, useTypeLookups } from '@/hooks/useLookups';
import { formatMetricTarget, METRIC_TARGET } from '@/utils/metric-targets';
import {
  conditionFromDraft,
  conditionWords,
  draftFromTarget,
  isPerUnitTarget,
  targetFromDraft,
  targetNoteConfig,
} from '@/utils/metric-target-draft';
import {
  getApiErrorMessage,
  type TargetApiError,
  targetApiError,
} from '@/utils/error-utils';
import type { TargetSummary } from '@/app/(protected)/metrics/components/MetricTargetBuilder';
import TargetSummaryText from '@/app/(protected)/metrics/components/TargetSummaryText';
import { REFERENCE_ANSWER_LABEL } from '@/app/(protected)/metrics/components/ReferenceAnswerField';
import { JUDGE_INPUT_LABELS, withJudgeInput } from '@/constants/judge-input';
import { RuleSummary } from '@/app/(protected)/metrics/components/RuleFields';
import MetricAuthoringFields from '@/app/(protected)/metrics/components/authoring/MetricAuthoringFields';
import { METRIC_TYPES } from '@/constants/metric-types';
import { describeRule, RULE_CLASSES, ruleConfig } from '@/utils/metric-rules';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { formatEvaluationSteps } from '@/utils/evaluation-steps';
import {
  initialMetricForm,
  metricFormValid,
  metricTargetChoices,
  RULE_SCORE,
  scoreFieldsFromForm,
  type MetricForm,
} from '@/utils/metric-form';
import {
  NEW_METRIC_CRUMB,
  PAGE_HEADERS,
  directoryCrumb,
} from '@/constants/page-headers';
import { NEW_METRIC_STEPS, newMetricTitle } from './new-metric-header';
import type { NewMetricInitialTarget } from '@/app/(protected)/metrics/new/components/new-metric-target';

const NO_TARGETS: MetricTargetChoice[] = [];
const NO_OPERATORS: ConditionOperatorChoice[] = [];

const steps = NEW_METRIC_STEPS;

interface NewMetricFormProps {
  type: string;
  /** Server-fetched data -- when present, skips the initial client fetch. */
  initialModels?: Model[];
  /** The target a link started the metric on, such as "Evaluate spans like this". */
  initialTarget?: NewMetricInitialTarget;
}

export default function NewMetricForm({
  type,
  initialModels,
  initialTarget,
}: NewMetricFormProps) {
  const router = useRouter();
  const notifications = useNotifications();
  const { data: session, status } = useSession();
  const theme = useTheme();
  const isRule = type === METRIC_TYPES.RULE;
  // Rules run in Rhesis itself; judges written here are the organization's own.
  const backendTypeValue = isRule ? 'rhesis' : 'custom';
  const { data: allTypeLookups } = useTypeLookups(
    `(type_name eq 'MetricType' and type_value eq '${type}') or (type_name eq 'BackendType' and type_value eq '${backendTypeValue}')`
  );
  const { data: targetOptions } = useMetricTargetOptions();
  const allTargets = targetOptions?.targets ?? NO_TARGETS;
  const operators = targetOptions?.operators ?? NO_OPERATORS;
  const [activeStep, setActiveStep] = React.useState(0);
  const [formData, setFormData] = React.useState<MetricForm>(() =>
    initialTarget
      ? {
          ...initialMetricForm,
          target: draftFromTarget(
            initialTarget.target,
            METRIC_TARGET.TURN,
            null,
            initialTarget.savedTarget
          ),
        }
      : initialMetricForm
  );
  const [tags, setTags] = React.useState<string[]>([]);
  // The draft's summary as the preview words it, for the confirmation step.
  const [targetSummary, setTargetSummary] =
    React.useState<TargetSummary | null>(null);
  // The preview's refusal of the target blocks Next; a save's is shown on its row.
  const [targetRefusal, setTargetRefusal] =
    React.useState<TargetApiError | null>(null);
  const [saveTargetError, setSaveTargetError] =
    React.useState<TargetApiError | null>(null);
  const [models, setModels] = React.useState<Model[]>(initialModels ?? []);
  const [isLoadingModels, setIsLoadingModels] = React.useState(
    initialModels === undefined
  );
  const [isCreating, setIsCreating] = React.useState(false);
  const [showErrors, setShowErrors] = React.useState(false);

  // Fetch models on component mount
  React.useEffect(() => {
    if (initialModels !== undefined) return;

    const fetchModels = async () => {
      if (!isAuthenticated(status)) return;

      try {
        setIsLoadingModels(true);
        const apiClient = new ApiClientFactory();
        const modelsClient = apiClient.getModelsClient();
        const response = await modelsClient.getModels({
          sort_by: 'name',
          sort_order: 'asc',
          skip: 0,
          limit: 100,
        });
        setModels(response.data || []); // Use .data instead of .items
      } catch (_error) {
        notifications.show('Failed to load evaluation models', {
          severity: 'error',
        });
      } finally {
        setIsLoadingModels(false);
      }
    };

    fetchModels();
  }, [notifications, status, initialModels]);

  const isStepValid = React.useCallback(
    (): boolean =>
      !targetRefusal &&
      metricFormValid(formData, isRule, allTargets, operators),
    [formData, isRule, allTargets, operators, targetRefusal]
  );

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (activeStep !== steps.length - 1) {
      // If not on the final step, don't submit
      return;
    }

    setIsCreating(true);

    try {
      if (!isAuthenticated(status)) {
        throw new Error(
          'No session token available. Please try logging in again.'
        );
      }

      const apiClient = new ApiClientFactory();
      const metricsClient = apiClient.getMetricsClient();

      const typeLookups = (allTypeLookups ?? []).filter(
        lookup =>
          lookup.type_name === 'MetricType' && lookup.type_value === type
      );
      const backendTypes = (allTypeLookups ?? []).filter(
        lookup =>
          lookup.type_name === 'BackendType' &&
          lookup.type_value === backendTypeValue
      );

      if (!typeLookups.length) {
        throw new Error('Invalid metric type');
      }

      if (!backendTypes.length) {
        throw new Error(`Backend type "${backendTypeValue}" not found`);
      }

      const target = targetFromDraft(formData.target, allTargets, operators);
      // Tags are added separately, after the metric exists.
      const metricRequest: MetricCreate = isRule
        ? {
            name: formData.name,
            description: formData.description || '',
            tags: [],
            // The column needs text; for a rule it is the rule in one line.
            evaluation_prompt: describeRule(formData.rule),
            score_type: SCORE_TYPES.NUMERIC,
            min_score: RULE_SCORE.min,
            max_score: RULE_SCORE.max,
            threshold: RULE_SCORE.threshold,
            threshold_operator: '>=',
            explanation: '',
            class_name: formData.rule.ruleClass,
            // A response rule compares against the expected response.
            ground_truth_required:
              formData.rule.ruleClass === RULE_CLASSES.RESPONSE,
            metric_type_id: typeLookups[0].id as UUID,
            backend_type_id: backendTypes[0].id as UUID,
            owner_id: session?.user?.id as UUID,
            config: {
              ...ruleConfig(formData.rule),
              target,
              ...targetNoteConfig(formData.target),
            },
          }
        : {
            name: formData.name,
            description: formData.description || '',
            tags: [], // Tags will be assigned separately after creation
            evaluation_prompt: formData.evaluation_prompt,
            evaluation_steps: formatEvaluationSteps(formData.evaluation_steps),
            reasoning: formData.reasoning || '',
            ...scoreFieldsFromForm(formData),
            explanation: formData.explanation || '',
            ground_truth_required: formData.ground_truth_required,
            metric_type_id: typeLookups[0].id as UUID,
            backend_type_id: backendTypes[0].id as UUID,
            model_id: formData.model_id
              ? (formData.model_id as UUID)
              : undefined,
            owner_id: session?.user?.id as UUID,
            config: withJudgeInput(
              { target, ...targetNoteConfig(formData.target) },
              formData.judge_input
            ),
          };

      // Create the metric
      const savedTarget = formData.target.savedTarget;
      const createdMetric = await metricsClient.createMetric(
        savedTarget
          ? { ...metricRequest, saved_target_id: savedTarget.id }
          : metricRequest
      );

      // If tags are present, assign them to the metric
      if (tags.length > 0) {
        const tagsClient = apiClient.getTagsClient();

        // Assign each tag to the metric
        for (const tagName of tags) {
          try {
            await tagsClient.assignTagToEntity(
              EntityType.METRIC,
              createdMetric.id,
              {
                name: tagName,
                organization_id: session?.user?.organization_id as UUID,
                user_id: session?.user?.id as UUID,
              }
            );
          } catch (tagError) {
            // Log error but don't fail the whole operation
            console.error(`Failed to assign tag "${tagName}":`, tagError);
          }
        }
      }

      // What the create noticed, such as a condition on a key no recent span carries.
      const warnings = createdMetric.warnings ?? [];
      notifications.show(
        warnings.length
          ? `Metric created. ${warnings.join(' ')}`
          : 'Metric created successfully',
        { severity: warnings.length ? 'warning' : 'success' }
      );
      router.push('/metrics?tab=directory');
    } catch (error) {
      const refusal = targetApiError(error);
      if (refusal) {
        // Back to the builder, with the refusal on the row it names.
        setSaveTargetError(refusal);
        setActiveStep(0);
        notifications.show(`The target was refused: ${refusal.message}`, {
          severity: 'error',
        });
      } else {
        notifications.show(
          getApiErrorMessage(error, 'Failed to create metric'),
          { severity: 'error' }
        );
      }
    } finally {
      setIsCreating(false);
    }
  };

  const handleNext = (event: React.MouseEvent) => {
    event.preventDefault(); // Prevent any form submission
    if (!isStepValid()) {
      setShowErrors(true);
      return;
    }
    setShowErrors(false);
    setActiveStep(prevStep => prevStep + 1);
  };

  const handleBack = (event: React.MouseEvent) => {
    event.preventDefault(); // Prevent any form submission
    setShowErrors(false);
    setActiveStep(prevStep => prevStep - 1);
  };

  const renderMetricInformation = () => (
    <MetricAuthoringFields
      value={formData}
      onChange={setFormData}
      isRule={isRule}
      models={models}
      isLoadingModels={isLoadingModels}
      showErrors={showErrors}
      backendType={backendTypeValue}
      allTargets={allTargets}
      generalExtra={
        <BaseTag
          value={tags}
          onChange={setTags}
          label="Tags"
          placeholder="Add tags (press Enter or comma to add)"
          helperText="Add relevant tags to help organize and find this metric later"
          chipColor="primary"
          addOnBlur
          delimiters={[',', 'Enter']}
          size="small"
        />
      }
      onTargetSummaryChange={setTargetSummary}
      targetSaveError={saveTargetError}
      onTargetEdit={() => setSaveTargetError(null)}
      onTargetErrorChange={setTargetRefusal}
    />
  );

  const renderConfirmation = () => (
    <Box>
      {/* General Section Review */}
      <Box sx={{ mb: 5 }}>
        <Typography variant="h6" sx={{ mb: 2, color: 'primary.main' }}>
          General Information
        </Typography>

        <Box sx={{ mb: 2 }}>
          <Typography
            variant="subtitle2"
            color="text.secondary"
            sx={{ fontWeight: 'medium' }}
          >
            Name
          </Typography>
          <Typography sx={{ color: 'text.primary' }}>
            {formData.name}
          </Typography>
        </Box>

        <Box sx={{ mb: 2 }}>
          <Typography
            variant="subtitle2"
            color="text.secondary"
            sx={{ fontWeight: 'medium' }}
          >
            Description
          </Typography>
          <Typography sx={{ color: 'text.primary' }}>
            {formData.description || 'No description provided'}
          </Typography>
        </Box>

        <Box>
          <Typography
            variant="subtitle2"
            color="text.secondary"
            sx={{ fontWeight: 'medium', mb: 1 }}
          >
            Tags
          </Typography>
          <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1 }}>
            {tags.length > 0 ? (
              tags.map(tag => (
                <Chip key={tag} label={tag} color="primary" variant="filled" />
              ))
            ) : (
              <Typography
                variant="body2"
                sx={{ color: 'text.secondary', fontStyle: 'italic' }}
              >
                No tags added
              </Typography>
            )}
          </Box>
        </Box>
      </Box>

      {isRule ? renderRuleConfirmation() : renderJudgeConfirmation()}
    </Box>
  );

  // Every condition the target is saved with, so none is a surprise later.
  const sentConditions = isPerUnitTarget(formData.target.on, allTargets)
    ? formData.target.conditions.filter(
        c => conditionFromDraft(c, operators) !== null
      )
    : [];

  // Under the rule a subtitle names it; a judge gives the target its own section.
  const renderTargetConfirmation = (subtitle = true) => (
    <Box sx={{ mb: 3 }}>
      {subtitle && (
        <Typography
          variant="subtitle2"
          color="text.secondary"
          sx={{ fontWeight: 'medium', mb: 1 }}
        >
          Target
        </Typography>
      )}
      <Chip
        label={formatMetricTarget(
          targetFromDraft(formData.target, allTargets, operators),
          metricTargetChoices(isRule, formData.rule, allTargets)
        )}
        color="primary"
        variant="filled"
      />
      {targetSummary && (
        <Typography variant="body2" sx={{ mt: 1 }}>
          Judges <TargetSummaryText summary={targetSummary.target} />.
          {targetSummary.passRule && ` ${targetSummary.passRule}`}
        </Typography>
      )}
      {sentConditions.length > 0 && (
        <Box sx={{ mt: 1 }} data-testid="confirm-target-conditions">
          <Typography variant="body2" color="text.secondary">
            {sentConditions.length === 1 ? 'Condition' : 'Conditions'}
          </Typography>
          <Box component="ul" sx={{ m: 0, pl: 2.5 }}>
            {sentConditions.map(c => (
              <Typography component="li" variant="body2" key={c.id}>
                {conditionWords(c)}
              </Typography>
            ))}
          </Box>
        </Box>
      )}
    </Box>
  );

  const renderRuleConfirmation = () => (
    <Box>
      <Typography variant="h6" sx={{ mb: 2, color: 'primary.main' }}>
        Rule
      </Typography>
      <Box sx={{ mb: 3 }}>
        <Typography
          variant="subtitle2"
          color="text.secondary"
          sx={{ fontWeight: 'medium', mb: 1 }}
        >
          Passes when
        </Typography>
        <RuleSummary draft={formData.rule} />
      </Box>
      {renderTargetConfirmation()}
    </Box>
  );

  const renderJudgeConfirmation = () => (
    <>
      {/* Evaluation Section Review */}
      <Box sx={{ mb: 5 }}>
        <Typography variant="h6" sx={{ mb: 2, color: 'primary.main' }}>
          Evaluation Process
        </Typography>

        <Box sx={{ mb: 3 }}>
          <Typography
            variant="subtitle2"
            color="text.secondary"
            sx={{ fontWeight: 'medium', mb: 1 }}
          >
            Evaluation Model
          </Typography>
          <Typography sx={{ color: 'text.primary' }}>
            {models.find(model => model.id === formData.model_id)?.name ||
              DEFAULT_MODEL_LABEL}
          </Typography>
        </Box>

        <Box sx={{ mb: 3 }}>
          <Typography
            variant="subtitle2"
            color="text.secondary"
            sx={{ fontWeight: 'medium', mb: 1 }}
          >
            Evaluation Prompt
          </Typography>
          <Box
            sx={{
              p: 2,
              bgcolor: 'action.hover',
              borderRadius: theme.shape.borderRadius / 4,
              border: 1,
              borderColor: 'divider',
            }}
          >
            <Typography
              sx={{
                fontFamily: 'monospace',
                fontSize: theme.typography.body2.fontSize,
                whiteSpace: 'pre-wrap',
                color: 'text.primary',
              }}
            >
              {formData.evaluation_prompt}
            </Typography>
          </Box>
        </Box>

        <Box sx={{ mb: 3 }}>
          <Typography
            variant="subtitle2"
            color="text.secondary"
            sx={{ fontWeight: 'medium', mb: 1 }}
          >
            Evaluation Steps
          </Typography>
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            {formData.evaluation_steps
              ?.filter(step => step.trim())
              .map((step, index) => (
                <Box
                  key={index}
                  sx={{
                    p: 2,
                    bgcolor: 'action.hover',
                    borderRadius: theme.shape.borderRadius / 4,
                    position: 'relative',
                    pl: 4,
                    border: 1,
                    borderColor: 'divider',
                  }}
                >
                  <Typography
                    sx={{
                      position: 'absolute',
                      left: 12,
                      top: 12,
                      color: 'text.secondary',
                      fontWeight: 'bold',
                      fontSize: theme.typography.body2.fontSize,
                    }}
                  >
                    {index + 1}
                  </Typography>
                  <Typography
                    variant="body2"
                    sx={{
                      color: 'text.primary',
                    }}
                  >
                    {step}
                  </Typography>
                </Box>
              ))}
          </Box>
        </Box>

        <Box>
          <Typography
            variant="subtitle2"
            color="text.secondary"
            sx={{ fontWeight: 'medium', mb: 1 }}
          >
            Reasoning Instructions
          </Typography>
          <Box
            sx={{
              p: 2,
              bgcolor: 'action.hover',
              borderRadius: theme.shape.borderRadius / 4,
              border: 1,
              borderColor: 'divider',
            }}
          >
            <Typography
              sx={{
                fontFamily: 'monospace',
                fontSize: theme.typography.body2.fontSize,
                whiteSpace: 'pre-wrap',
                color: 'text.primary',
              }}
            >
              {formData.reasoning}
            </Typography>
          </Box>
        </Box>
      </Box>

      {/* Result Configuration */}
      <Box>
        <Typography variant="h6" sx={{ mb: 2, color: 'primary.main' }}>
          Result Configuration
        </Typography>

        <Box sx={{ mb: 3 }}>
          <Typography
            variant="subtitle2"
            color="text.secondary"
            sx={{ fontWeight: 'medium', mb: 1 }}
          >
            Score Type
          </Typography>
          <Chip
            label={
              formData.score_type === SCORE_TYPES.CATEGORICAL
                ? 'Categorical'
                : 'Numeric'
            }
            color="primary"
            variant="filled"
          />
        </Box>

        {formData.score_type === SCORE_TYPES.CATEGORICAL && (
          <>
            <Box sx={{ mb: 3 }}>
              <Typography
                variant="subtitle2"
                color="text.secondary"
                sx={{ fontWeight: 'medium', mb: 1 }}
              >
                Categories
              </Typography>
              <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1 }}>
                {formData.categories && formData.categories.length > 0 ? (
                  formData.categories.map(category => (
                    <Chip
                      key={category}
                      label={category}
                      color="primary"
                      variant="outlined"
                    />
                  ))
                ) : (
                  <Typography variant="body2" sx={{ color: 'text.secondary' }}>
                    No categories defined
                  </Typography>
                )}
              </Box>
            </Box>

            <Box sx={{ mb: 3 }}>
              <Typography
                variant="subtitle2"
                color="text.secondary"
                sx={{ fontWeight: 'medium', mb: 1 }}
              >
                Passing Categories
              </Typography>
              <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1 }}>
                {formData.passing_categories &&
                formData.passing_categories.length > 0 ? (
                  formData.passing_categories.map(category => (
                    <Chip
                      key={category}
                      label={category}
                      color="success"
                      variant="filled"
                    />
                  ))
                ) : (
                  <Typography variant="body2" sx={{ color: 'text.secondary' }}>
                    No passing categories selected
                  </Typography>
                )}
              </Box>
            </Box>
          </>
        )}

        {formData.score_type === SCORE_TYPES.NUMERIC && (
          <Box sx={{ display: 'flex', gap: 3, mb: 3 }}>
            <Box>
              <Typography
                variant="subtitle2"
                color="text.secondary"
                sx={{ fontWeight: 'medium' }}
              >
                Min Score
              </Typography>
              <Typography
                sx={{
                  fontSize: theme.typography.subtitle1.fontSize,
                  fontWeight: 500,
                  color: 'text.primary',
                }}
              >
                {formData.min_score}
              </Typography>
            </Box>
            <Box>
              <Typography
                variant="subtitle2"
                color="text.secondary"
                sx={{ fontWeight: 'medium' }}
              >
                Max Score
              </Typography>
              <Typography
                sx={{
                  fontSize: theme.typography.subtitle1.fontSize,
                  fontWeight: 500,
                  color: 'text.primary',
                }}
              >
                {formData.max_score}
              </Typography>
            </Box>
            <Box>
              <Typography
                variant="subtitle2"
                color="text.secondary"
                sx={{ fontWeight: 'medium' }}
              >
                Threshold
              </Typography>
              <Typography
                sx={{
                  fontSize: theme.typography.subtitle1.fontSize,
                  fontWeight: 500,
                  color: 'success.main',
                }}
              >
                {formData.threshold} {formData.threshold_operator}
              </Typography>
            </Box>
          </Box>
        )}
      </Box>

      <Box sx={{ mt: 5 }}>
        <Typography variant="h6" sx={{ mb: 2, color: 'primary.main' }}>
          Target
        </Typography>
        {renderTargetConfirmation(false)}
      </Box>

      <Box sx={{ mt: 5 }}>
        <Typography variant="h6" sx={{ mb: 2, color: 'primary.main' }}>
          Judge
        </Typography>
        <Box sx={{ mb: 3 }}>
          <Typography
            variant="subtitle2"
            color="text.secondary"
            sx={{ fontWeight: 'medium', mb: 1 }}
          >
            The judge reads
          </Typography>
          <Typography>{JUDGE_INPUT_LABELS[formData.judge_input]}</Typography>
        </Box>
        <Box sx={{ mb: 3 }}>
          <Typography
            variant="subtitle2"
            color="text.secondary"
            sx={{ fontWeight: 'medium', mb: 1 }}
          >
            {REFERENCE_ANSWER_LABEL}
          </Typography>
          <Typography>
            {formData.ground_truth_required ? 'Yes' : 'No'}
          </Typography>
        </Box>
        <Box>
          <Typography
            variant="subtitle2"
            color="text.secondary"
            sx={{ fontWeight: 'medium', mb: 1 }}
          >
            Result explanation
          </Typography>
          <Box
            sx={{
              p: 2,
              bgcolor: 'action.hover',
              borderRadius: theme.shape.borderRadius / 4,
              border: 1,
              borderColor: 'divider',
            }}
          >
            <Typography
              sx={{
                fontFamily: 'monospace',
                fontSize: theme.typography.body2.fontSize,
                whiteSpace: 'pre-wrap',
                color: 'text.primary',
              }}
            >
              {formData.explanation}
            </Typography>
          </Box>
        </Box>
      </Box>
    </>
  );

  const getStepContent = (step: number) => {
    switch (step) {
      case 0:
        return renderMetricInformation();
      case 1:
        return renderConfirmation();
      default:
        return null;
    }
  };

  const getTitle = () => newMetricTitle(type);

  useDocumentTitle(getTitle());

  return (
    <PageLayout
      title={getTitle()}
      breadcrumbs={[
        directoryCrumb(PAGE_HEADERS.metrics),
        { label: NEW_METRIC_CRUMB },
      ]}
    >
      <Box sx={{ width: '100%' }}>
        <Box
          sx={{
            display: 'flex',
            justifyContent: 'center',
            mb: 4,
            mt: 4,
          }}
        >
          <Box sx={{ maxWidth: theme => theme.spacing(75), width: '100%' }}>
            <Stepper activeStep={activeStep}>
              {steps.map(label => (
                <Step key={label}>
                  <StepLabel>{label}</StepLabel>
                </Step>
              ))}
            </Stepper>
          </Box>
        </Box>

        <Paper sx={{ p: 4 }}>
          <form onSubmit={handleSubmit}>
            {getStepContent(activeStep)}

            <Box
              sx={{
                display: 'flex',
                justifyContent: 'space-between',
                gap: 2,
                mt: 4,
              }}
            >
              <Button
                startIcon={<ArrowBackIcon />}
                onClick={
                  activeStep === 0 ? () => router.push('/metrics') : handleBack
                }
                type="button"
                disabled={isCreating}
              >
                {activeStep === 0 ? 'Cancel' : 'Back'}
              </Button>

              {activeStep === steps.length - 1 ? (
                <Button
                  type="submit"
                  variant="contained"
                  color="primary"
                  disabled={isCreating}
                  startIcon={
                    isCreating ? <CircularProgress size={20} /> : undefined
                  }
                >
                  {isCreating ? 'Creating...' : 'Create Metric'}
                </Button>
              ) : (
                <Button variant="contained" onClick={handleNext} type="button">
                  Next
                </Button>
              )}
            </Box>
          </form>
        </Paper>
      </Box>
    </PageLayout>
  );
}
