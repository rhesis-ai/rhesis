/**
 * What a metric's authoring fields hold, shared by the project's new-metric form and a
 * test's own metrics, with the checks and the conversions both of them save through.
 */

import { SCORE_TYPES, type ScoreTypeValue } from '@/constants/score-types';
import {
  JUDGE_INPUT,
  JUDGE_INPUT_CLASSES,
  JUDGE_INPUT_KEY,
  judgeInputOf,
  type JudgeInputValue,
} from '@/constants/judge-input';
import { questionProblem } from '@/constants/question-names';
import type {
  ConditionOperatorChoice,
  MetricTarget,
  MetricTargetChoice,
  ThresholdOperator,
} from '@/utils/api-client/interfaces/metric';
import type { TestMetric } from '@/utils/api-client/interfaces/test-spec';
import {
  formatEvaluationSteps,
  parseEvaluationSteps,
} from '@/utils/evaluation-steps';
import {
  initialRuleDraft,
  isRuleClass,
  ruleConfig,
  ruleDraftError,
  ruleDraftFromConfig,
  ruleTargetChoices,
  type RuleDraft,
} from '@/utils/metric-rules';
import {
  draftFromTarget,
  draftProblem,
  targetFromDraft,
  type TargetDraft,
} from '@/utils/metric-target-draft';
import {
  METRIC_TARGET,
  offeredTargetsWithCustom,
} from '@/utils/metric-targets';
import { validateScore } from '@/utils/validation';

export interface MetricForm {
  name: string;
  description: string;
  evaluation_prompt: string;
  evaluation_steps: string[];
  reasoning: string;
  score_type: ScoreTypeValue;
  categories: string[];
  passing_categories: string[];
  // Raw text from the number inputs, not numbers: a partially typed value
  // ('', '-', '0.') has no numeric form. Parsed when saved.
  min_score: string;
  max_score: string;
  threshold: string;
  threshold_operator: ThresholdOperator;
  explanation: string;
  model_id: string;
  target: TargetDraft;
  judge_input: JudgeInputValue;
  ground_truth_required: boolean;
  rule: RuleDraft;
}

export const initialMetricForm: MetricForm = {
  name: '',
  description: '',
  evaluation_prompt: '',
  evaluation_steps: [''],
  reasoning: '',
  score_type: SCORE_TYPES.NUMERIC,
  categories: [],
  passing_categories: [],
  min_score: '',
  max_score: '',
  threshold: '',
  threshold_operator: '>=',
  explanation: '',
  model_id: '',
  target: draftFromTarget(null, METRIC_TARGET.TURN),
  judge_input: JUDGE_INPUT.INPUT_OUTPUT,
  ground_truth_required: false,
  rule: initialRuleDraft,
};

// A rule is fixed to pass at a score of 1; it reports 1 or 0.
export const RULE_SCORE = { min: 0, max: 1, threshold: 1 } as const;

/** The targets a metric can take: a rule's, else every one, plus "Custom spans". */
export function metricTargetChoices(
  isRule: boolean,
  rule: RuleDraft,
  allTargets: MetricTargetChoice[],
  groundTruthRequired = false,
  /** The target it has, offered even when a new metric wouldn't get it. */
  current?: string
): MetricTargetChoice[] {
  return isRule
    ? offeredTargetsWithCustom(ruleTargetChoices(rule.ruleClass, allTargets))
    : offeredTargetsWithCustom(
        // A judge reads the same of the run as of the conversation.
        allTargets.filter(
          c => c.on !== METRIC_TARGET.RUN || current === METRIC_TARGET.RUN
        ),
        { groundTruthRequired }
      );
}

/** Whether the fields are complete enough to save. */
export function metricFormValid(
  form: MetricForm,
  isRule: boolean,
  allTargets: MetricTargetChoice[],
  operators: ConditionOperatorChoice[],
  /** The judge's class sets its own scoring, which the fields don't show. */
  fixedScoring = false
): boolean {
  if (!form.name.trim()) return false;
  if (draftProblem(form.target, allTargets, operators) !== null) return false;
  if (isRule) return ruleDraftError(form.rule) === null;
  if (!form.evaluation_prompt.trim()) return false;
  if (fixedScoring) return true;
  const says = [
    form.evaluation_prompt,
    ...form.evaluation_steps,
    form.reasoning,
  ].join('\n');
  if (questionProblem(says, form.target.on)) return false;
  if (form.score_type === SCORE_TYPES.NUMERIC) {
    return [form.min_score, form.max_score, form.threshold].every(
      value => validateScore(value).isValid
    );
  }
  return form.categories.length >= 2 && form.passing_categories.length >= 1;
}

/** The scoring a judge is saved with: the chosen type's fields, the other type's cleared. */
export function scoreFieldsFromForm(form: MetricForm) {
  const numeric = form.score_type === SCORE_TYPES.NUMERIC;
  // Number, not parseFloat: validateScore rejects what Number rejects, so the
  // two agree on what reaches the API.
  return {
    score_type: form.score_type,
    categories: numeric ? undefined : form.categories,
    passing_categories: numeric ? undefined : form.passing_categories,
    min_score: numeric ? Number(form.min_score) : undefined,
    max_score: numeric ? Number(form.max_score) : undefined,
    threshold: numeric ? Number(form.threshold) : undefined,
    threshold_operator: numeric ? form.threshold_operator : undefined,
  };
}

/** The judge classes a test's judge is saved as, by score type. */
const TEST_JUDGE_CLASS = {
  [SCORE_TYPES.NUMERIC]: 'NumericJudge',
  [SCORE_TYPES.CATEGORICAL]: 'CategoricalJudge',
} as const;

/** Whether the fields write a judge of this class whole: its scoring and what it reads. */
export function isFormJudgeClass(className: string | null | undefined) {
  return !className || JUDGE_INPUT_CLASSES.includes(className);
}

/** Test metrics run in Rhesis. */
export const TEST_METRIC_BACKEND = 'rhesis';

/** A score as the number inputs hold it. */
export const scoreText = (value: number | null | undefined, fallback = '') =>
  value == null ? fallback : String(value);

/** A new test judge starts on a 0 to 1 scale, passing at 0.5. */
const TEST_JUDGE_SCALE = { min: '0', max: '1', threshold: '0.5' } as const;

/** The fields for one of a test's metrics, or for a new one pointing at `target`. */
export function metricFormFromTestMetric(
  metric: TestMetric | null,
  target: MetricTarget
): { form: MetricForm; isRule: boolean } {
  const isRule = isRuleClass(metric?.class_name);
  const parameters = metric?.parameters ?? null;
  const modelId = parameters?.model_id;
  const steps = parseEvaluationSteps(metric?.evaluation_steps);
  return {
    isRule,
    form: {
      ...initialMetricForm,
      name: metric?.name ?? '',
      description: metric?.description ?? '',
      evaluation_prompt: metric?.evaluation_prompt ?? '',
      evaluation_steps: steps.length ? steps : [''],
      reasoning: metric?.reasoning ?? '',
      score_type:
        metric?.score_type === SCORE_TYPES.CATEGORICAL ||
        metric?.class_name === TEST_JUDGE_CLASS[SCORE_TYPES.CATEGORICAL]
          ? SCORE_TYPES.CATEGORICAL
          : SCORE_TYPES.NUMERIC,
      categories: metric?.categories ?? [],
      passing_categories: metric?.passing_categories ?? [],
      min_score: scoreText(metric?.min_score, TEST_JUDGE_SCALE.min),
      max_score: scoreText(metric?.max_score, TEST_JUDGE_SCALE.max),
      threshold: scoreText(metric?.threshold, TEST_JUDGE_SCALE.threshold),
      threshold_operator: metric?.threshold_operator ?? '>=',
      explanation: metric?.explanation ?? '',
      model_id: typeof modelId === 'string' ? modelId : '',
      judge_input: judgeInputOf(parameters, metric?.class_name),
      ground_truth_required: metric?.requires_ground_truth === true,
      rule: isRule
        ? ruleDraftFromConfig(metric?.class_name, parameters)
        : initialRuleDraft,
      target: draftFromTarget(metric?.target ?? target, target.on),
    },
  };
}

/**
 * One of a test's metrics from the fields. Editing keeps what the fields don't show (its
 * id, a judge's own class); switching between judge and rule starts over. A judge's model
 * and what it reads go in `parameters`, as the backend flattens a project metric's.
 */
export function testMetricFromForm(
  form: MetricForm,
  isRule: boolean,
  stored: TestMetric | null,
  allTargets: MetricTargetChoice[],
  operators: ConditionOperatorChoice[]
): TestMetric {
  const kept =
    stored && isRuleClass(stored.class_name) === isRule ? stored : null;
  const base = {
    ...kept,
    id: stored?.id ?? crypto.randomUUID(),
    name: form.name.trim(),
    description: form.description.trim() || null,
    backend: kept?.backend ?? TEST_METRIC_BACKEND,
    target: targetFromDraft(form.target, allTargets, operators),
  };
  if (isRule) {
    return {
      ...base,
      class_name: form.rule.ruleClass,
      parameters: ruleConfig(form.rule),
    };
  }
  const steps = formatEvaluationSteps(form.evaluation_steps);
  const { model_id: _model, ...keptParameters } = kept?.parameters ?? {};
  const fields = {
    ...base,
    evaluation_prompt: form.evaluation_prompt.trim(),
    evaluation_steps: steps || null,
    reasoning: form.reasoning.trim() || null,
    explanation: form.explanation.trim() || null,
  };
  const model = form.model_id ? { model_id: form.model_id } : {};
  // A judge of its own class (a trajectory judge, say) keeps it, its scoring and what it reads.
  if (kept && !isFormJudgeClass(kept.class_name)) {
    return {
      ...fields,
      class_name: kept.class_name,
      parameters: { ...keptParameters, ...model },
    };
  }
  return {
    ...fields,
    ...scoreFieldsFromForm(form),
    class_name: TEST_JUDGE_CLASS[form.score_type],
    requires_ground_truth: form.ground_truth_required,
    parameters: {
      ...keptParameters,
      [JUDGE_INPUT_KEY]: form.judge_input,
      ...model,
    },
  };
}
