import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';

/** What a result was asked, also when its test was edited or deleted since. */
export const askedPrompt = (
  result: TestResultDetail
): TestResultDetail['prompt'] => result.prompt ?? result.test?.prompt;
