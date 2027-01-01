import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';
import TestTechnicalCard from '../TestTechnicalCard';

const mockUpdateTest = jest.fn().mockResolvedValue({});
const mockUpdatePrompt = jest.fn().mockResolvedValue({});

jest.mock('next/navigation', () => ({
  useRouter: () => ({ refresh: jest.fn() }),
}));

jest.mock('@/components/common/Can', () => ({
  useCan: () => true,
  useCanWithStatus: () => ({ allowed: true, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));

jest.mock('@/hooks/useFiles', () => ({
  useFiles: () => ({ files: [], isLoading: false }),
}));

jest.mock('@/components/common/FileAttachmentList', () => () => null);
jest.mock('@/components/common/MultiFileUpload', () => () => null);

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestsClient: () => ({ updateTest: mockUpdateTest }),
    getPromptsClient: () => ({ updatePrompt: mockUpdatePrompt }),
  })),
}));

const test1 = {
  id: 'test-1',
  prompt_id: 'shared-prompt',
  test_type: { type_value: 'Single-Turn' },
  prompt: {
    id: 'shared-prompt',
    content: 'What is the refund window?',
    expected_response: '30 days',
    language_code: 'de',
  },
} as unknown as TestDetail;

async function saveExpectedResponse(value: string) {
  render(<TestTechnicalCard test={test1} />);
  fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
  fireEvent.change(screen.getByLabelText('Expected Response'), {
    target: { value },
  });
  fireEvent.click(screen.getByRole('button', { name: /save/i }));
  await waitFor(() => expect(mockUpdateTest).toHaveBeenCalledTimes(1));
}

describe('TestTechnicalCard', () => {
  beforeEach(() => jest.clearAllMocks());

  it('saves through the test, so tests sharing the prompt keep theirs', async () => {
    await saveExpectedResponse('14 days');

    expect(mockUpdateTest).toHaveBeenCalledWith('test-1', {
      prompt: {
        content: 'What is the refund window?',
        expected_response: '14 days',
        language_code: 'de',
      },
    });
    expect(mockUpdatePrompt).not.toHaveBeenCalled();
  });

  it('saves a cleared expected response as none', async () => {
    await saveExpectedResponse('');

    const [, update] = mockUpdateTest.mock.calls[0];
    expect(update.prompt.expected_response).toBeUndefined();
  });
});
