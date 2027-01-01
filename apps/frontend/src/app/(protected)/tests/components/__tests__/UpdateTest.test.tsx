import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';
import UpdateTest from '../UpdateTest';

const mockUpdateTest = jest.fn().mockResolvedValue({});
const mockUpdatePrompt = jest.fn().mockResolvedValue({});

const mockRequirement = {
  id: '11111111-1111-4111-8111-111111111111',
  name: 'Accuracy',
};
const mockTopic = { id: 't-1', name: 'Refunds' };
const mockCategory = { id: 'c-1', name: 'Policy' };

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestsClient: () => ({ updateTest: mockUpdateTest }),
    getPromptsClient: () => ({ updatePrompt: mockUpdatePrompt }),
    getRequirementClient: () => ({
      getRequirements: async () => [mockRequirement],
      getRequirement: async () => mockRequirement,
    }),
    getTopicClient: () => ({ getTopics: async () => [mockTopic] }),
    getCategoryClient: () => ({ getCategories: async () => [mockCategory] }),
    getUsersClient: () => ({ getAllUsers: async () => [] }),
    getStatusClient: () => ({ getStatuses: async () => [] }),
  })),
}));

const sharedPromptTest = {
  id: 'test-1',
  prompt_id: 'shared-prompt',
  requirement: mockRequirement,
  topic: mockTopic,
  category: mockCategory,
  prompt: {
    id: 'shared-prompt',
    content: 'What is the refund window?',
    expected_response: '30 days',
    language_code: 'de',
  },
} as unknown as TestDetail;

async function submit(question?: string) {
  const submitRef: React.MutableRefObject<(() => Promise<void>) | undefined> = {
    current: undefined,
  };
  const onError = jest.fn();
  await act(async () => {
    render(
      <UpdateTest
        test={sharedPromptTest}
        submitRef={submitRef}
        onError={onError}
      />
    );
  });
  if (question) {
    fireEvent.change(screen.getByDisplayValue('What is the refund window?'), {
      target: { value: question },
    });
  }
  await act(async () => submitRef.current?.());
  expect(onError.mock.calls).toEqual([]);
  return mockUpdateTest.mock.calls[0];
}

describe('UpdateTest', () => {
  beforeEach(() => jest.clearAllMocks());

  it('changes the question through the test and keeps its expected response', async () => {
    const [id, update] = await submit('How long can I return it?');

    expect(id).toBe('test-1');
    expect(update.prompt).toEqual({
      content: 'How long can I return it?',
      expected_response: '30 days',
      language_code: 'de',
    });
    expect(mockUpdatePrompt).not.toHaveBeenCalled();
  });

  it('leaves the prompt out when the question did not change', async () => {
    const [, update] = await submit();
    expect(update).not.toHaveProperty('prompt');
  });
});
