/**
 * Model type constants matching the backend Model.model_type values
 */
export const MODEL_TYPES = {
  LANGUAGE: 'language',
  EMBEDDING: 'embedding',
  // Answers typed questions only (e.g. Jev); can judge categorical metrics, can't generate text.
  DECISION: 'decision',
} as const;

/** OData filter for the type lookups that list model providers. */
export const PROVIDER_TYPE_LOOKUP_FILTER = "type_name eq 'ProviderType'";

export type ModelType = (typeof MODEL_TYPES)[keyof typeof MODEL_TYPES];

/** The choice that leaves a judge on the default evaluation model. */
export const DEFAULT_MODEL_LABEL = 'Default model';

/** What a model is picked for. */
export type ModelPurpose =
  | 'generation'
  | 'evaluation'
  | 'execution'
  | 'embedding';
export const DEFAULT_MODEL_HINT =
  'The evaluation model in your settings, else the platform default.';
