import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { askedPrompt } from '../asked-prompt';

const current = { id: 'new', content: 'New question' };

const result = (fields: object) => fields as unknown as TestResultDetail;

describe('askedPrompt', () => {
  it('is the prompt the result ran, also after an edit', () => {
    const asked = { id: 'old', content: 'Old question' };
    expect(
      askedPrompt(result({ prompt: asked, test: { prompt: current } }))
    ).toBe(asked);
  });

  it("falls back to the test's prompt", () => {
    expect(askedPrompt(result({ test: { prompt: current } }))).toBe(current);
  });
});
