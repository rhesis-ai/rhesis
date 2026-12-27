import type { TestMetric } from '@/utils/api-client/interfaces/test-spec';
import {
  initialMetricForm,
  metricFormFromTestMetric,
  metricFormValid,
  testMetricFromForm,
} from '@/utils/metric-form';

const turn = { on: 'turn' };
const targets = [
  { on: 'turn', label: 'Each turn', description: '', per_span: false },
];

const judge: TestMetric = {
  id: '00000000-0000-4000-8000-000000000001',
  name: 'Friendly',
  class_name: 'NumericJudge',
  backend: 'rhesis',
  evaluation_prompt: 'Is it friendly?',
  score_type: 'numeric',
  min_score: 0,
  max_score: 1,
  threshold: 0.5,
  parameters: { judge_input: 'input_output', model_id: 'm-1' },
};

function roundTrip(
  metric: TestMetric | null,
  change: (form: ReturnType<typeof metricFormFromTestMetric>['form']) => void,
  isRule?: boolean
) {
  const { form, isRule: stored } = metricFormFromTestMetric(metric, turn);
  change(form);
  return testMetricFromForm(form, isRule ?? stored, metric, targets, []);
}

describe('metric-form', () => {
  it('starts a new test judge on a 0 to 1 scale passing at 0.5', () => {
    const { form, isRule } = metricFormFromTestMetric(null, turn);
    expect(isRule).toBe(false);
    expect(form).toMatchObject({
      min_score: '0',
      max_score: '1',
      threshold: '0.5',
    });
  });

  it('opens a categorical judge stored without a score type as categorical', () => {
    const { form } = metricFormFromTestMetric(
      {
        ...judge,
        class_name: 'CategoricalJudge',
        score_type: null,
        categories: ['Good', 'Bad'],
        passing_categories: ['Good'],
      },
      turn
    );
    expect(form.score_type).toBe('categorical');
  });

  it('drops the model from parameters when it is cleared', () => {
    const saved = roundTrip(judge, form => {
      form.model_id = '';
    });
    expect(saved.parameters).toEqual({ judge_input: 'input_output' });
    expect(saved.id).toBe(judge.id);
  });

  it('keeps whether a test judge needs a reference answer', () => {
    const stored = { ...judge, requires_ground_truth: true };
    expect(roundTrip(stored, () => {}).requires_ground_truth).toBe(true);
  });

  it('starts over when a judge becomes a rule', () => {
    const saved = roundTrip(judge, () => {}, true);
    expect(saved.class_name).not.toBe('NumericJudge');
    expect(saved).not.toHaveProperty('evaluation_prompt');
    expect(saved.parameters).not.toHaveProperty('model_id');
    expect(saved.id).toBe(judge.id);
  });

  it('needs two categories and a passing one for a categorical judge', () => {
    const form = {
      ...initialMetricForm,
      name: 'Tone',
      evaluation_prompt: 'How is the tone?',
      score_type: 'categorical' as const,
      categories: ['Warm'],
      passing_categories: ['Warm'],
    };
    expect(metricFormValid(form, false, targets, [])).toBe(false);
    expect(
      metricFormValid(
        { ...form, categories: ['Warm', 'Cold'] },
        false,
        targets,
        []
      )
    ).toBe(true);
  });

  it('skips the scores of a judge whose class sets them', () => {
    const form = {
      ...initialMetricForm,
      name: 'Path',
      evaluation_prompt: 'Sensible path?',
    };
    expect(metricFormValid(form, false, targets, [])).toBe(false);
    expect(metricFormValid(form, false, targets, [], true)).toBe(true);
  });
});
