import { SCORE_TYPES } from '@/constants/score-types';
import { withJudgeInput, type JudgeInputValue } from '@/constants/judge-input';
import type {
  MetricDraft,
  MetricEstimateSubject,
  ScoreType,
  ThresholdOperator,
} from '@/utils/api-client/interfaces/metric';
import { formatEvaluationSteps } from '@/utils/evaluation-steps';

/** What the new-metric form holds that a cost estimate reads. */
export interface EstimateFormFields {
  evaluation_prompt: string;
  evaluation_steps: string[];
  reasoning: string;
  score_type: ScoreType;
  categories: string[];
  passing_categories: string[];
  /** Raw text from the number inputs. */
  min_score: string;
  max_score: string;
  threshold: string;
  threshold_operator: ThresholdOperator;
  model_id: string;
  judge_input: JudgeInputValue;
  ground_truth_required: boolean;
}

/** A number input's text as a number, or nothing while it isn't one yet. */
function typedNumber(text: string): number | undefined {
  if (!text.trim()) return undefined;
  const value = Number(text);
  return Number.isFinite(value) ? value : undefined;
}

/**
 * The metric the form is building, for the target preview to estimate: a rule
 * by its class (it makes no model calls), a judge by its criteria, scores,
 * model and what it reads.
 */
export function estimateSubjectForForm(
  form: EstimateFormFields,
  backendType: string,
  ruleClass: string | null
): MetricEstimateSubject {
  if (ruleClass) {
    return { metric: { class_name: ruleClass, backend_type: backendType } };
  }
  const numeric = form.score_type === SCORE_TYPES.NUMERIC;
  const metric: MetricDraft = {
    backend_type: backendType,
    score_type: form.score_type,
    evaluation_prompt: form.evaluation_prompt,
    evaluation_steps: formatEvaluationSteps(form.evaluation_steps),
    reasoning: form.reasoning,
    model_id: form.model_id || undefined,
    config: withJudgeInput({}, form.judge_input),
    ground_truth_required: form.ground_truth_required,
    ...(numeric
      ? {
          min_score: typedNumber(form.min_score),
          max_score: typedNumber(form.max_score),
          threshold: typedNumber(form.threshold),
          threshold_operator: form.threshold_operator,
        }
      : {
          categories: form.categories,
          passing_categories: form.passing_categories,
        }),
  };
  return { metric };
}
