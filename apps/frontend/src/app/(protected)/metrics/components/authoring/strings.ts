export const MODEL_COPY = {
  LOADING: 'Loading models...',
  NONE: 'No models available',
  CATEGORICAL_ONLY: 'Categorical metrics only',
  SCORE_TYPE_MOVED: (model: string) =>
    `${model} can only judge categorical metrics, so the score type was set to Categorical.`,
  MODEL_DROPPED: (model: string) =>
    `${model} can only judge categorical metrics, so it was unselected as the evaluation model.`,
} as const;
