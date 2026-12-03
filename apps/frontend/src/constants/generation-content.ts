/**
 * What a generation request asks for. Mirrors the backend `content` field on
 * the generate endpoints (services, test_sets, OWASP).
 */
export const GenerationContent = {
  QUESTIONS: 'questions',
  CONVERSATIONS: 'conversations',
  BOTH: 'both',
} as const;

export type GenerationContent =
  (typeof GenerationContent)[keyof typeof GenerationContent];

export const DEFAULT_GENERATION_CONTENT: GenerationContent =
  GenerationContent.QUESTIONS;

export const GENERATION_CONTENT_LABELS: Record<GenerationContent, string> = {
  [GenerationContent.QUESTIONS]: 'Questions',
  [GenerationContent.CONVERSATIONS]: 'Conversations',
  [GenerationContent.BOTH]: 'Both',
};

export const GENERATION_CONTENT_DESCRIPTIONS: Record<
  GenerationContent,
  string
> = {
  [GenerationContent.QUESTIONS]:
    'One message to your application, with the answer you expect back.',
  [GenerationContent.CONVERSATIONS]:
    'A goal that a simulated user works toward over several turns.',
  [GenerationContent.BOTH]: 'A mix of questions and conversations.',
};

/** Options in display order, for toggles and selects. */
export const GENERATION_CONTENT_OPTIONS: {
  value: GenerationContent;
  label: string;
}[] = Object.values(GenerationContent).map(value => ({
  value,
  label: GENERATION_CONTENT_LABELS[value],
}));

export function isGenerationContent(
  value: unknown
): value is GenerationContent {
  return (
    typeof value === 'string' &&
    (Object.values(GenerationContent) as string[]).includes(value)
  );
}

export function normalizeGenerationContent(
  value: string | null | undefined
): GenerationContent {
  return isGenerationContent(value) ? value : DEFAULT_GENERATION_CONTENT;
}

/** sessionStorage key for the generation wizard's choice. */
export const GENERATION_CONTENT_STORAGE_KEY = 'generationContent';
