import {
  estimateSubjectForForm,
  type EstimateFormFields,
} from '../metric-estimate-draft';

const FORM: EstimateFormFields = {
  evaluation_prompt: 'Refunds follow the policy.',
  evaluation_steps: ['Read the refund', 'Check the policy'],
  reasoning: '',
  score_type: 'numeric',
  categories: [],
  passing_categories: [],
  min_score: '0',
  max_score: '1',
  threshold: '0.',
  threshold_operator: '>=',
  model_id: '',
  judge_input: 'trace',
  ground_truth_required: true,
};

describe('estimateSubjectForForm', () => {
  it('sends a judge with its criteria, scores and what it reads', () => {
    const { metric } = estimateSubjectForForm(FORM, 'custom', null);

    expect(metric).toMatchObject({
      backend_type: 'custom',
      score_type: 'numeric',
      evaluation_prompt: 'Refunds follow the policy.',
      min_score: 0,
      max_score: 1,
      threshold: 0,
      threshold_operator: '>=',
      config: { judge_input: 'trace' },
      ground_truth_required: true,
    });
    expect(metric?.model_id).toBeUndefined();
    expect(metric?.categories).toBeUndefined();
  });

  it('leaves out a number not typed yet', () => {
    const { metric } = estimateSubjectForForm(
      { ...FORM, threshold: '', max_score: '-' },
      'custom',
      null
    );

    expect(metric?.threshold).toBeUndefined();
    expect(metric?.max_score).toBeUndefined();
  });

  it('sends a categorical judge its categories', () => {
    const { metric } = estimateSubjectForForm(
      {
        ...FORM,
        score_type: 'categorical',
        categories: ['good', 'bad'],
        passing_categories: ['good'],
        model_id: 'model-1',
      },
      'custom',
      null
    );

    expect(metric).toMatchObject({
      categories: ['good', 'bad'],
      passing_categories: ['good'],
      model_id: 'model-1',
    });
    expect(metric?.min_score).toBeUndefined();
  });

  it('sends a rule by its class alone', () => {
    expect(estimateSubjectForForm(FORM, 'rhesis', 'FieldRule')).toEqual({
      metric: { class_name: 'FieldRule', backend_type: 'rhesis' },
    });
  });
});
