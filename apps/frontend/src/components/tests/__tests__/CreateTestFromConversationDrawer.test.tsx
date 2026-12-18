import React from 'react';
import { render, screen, fireEvent, waitFor } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import CreateTestFromConversationDrawer from '../CreateTestFromConversationDrawer';
import { KEEP_AS } from '@/utils/spec-from-conversation';

const mockCreateBulk = jest.fn();
const EXTRACTED = {
  requirement: 'Accounts',
  topic: 'Support/Address',
  turns: [],
  simulation: {},
  expect: { goal: 'The address is changed' },
};
let mockExtraction: typeof EXTRACTED = EXTRACTED;

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getRequirementClient: () => ({ getRequirements: async () => [] }),
    getTopicClient: () => ({ getTopics: async () => [] }),
    getTestsClient: () => ({
      extractTestFromConversation: async () => mockExtraction,
      createTestsBulk: mockCreateBulk,
    }),
  })),
}));

const MESSAGES = [
  { role: 'user', content: 'Change my address' },
  { role: 'assistant', content: 'Sure, to what?' },
  { role: 'user', content: '12 Rue de Rivoli' },
  { role: 'assistant', content: 'Done.' },
];

// Axe over a whole drawer is slow on a loaded runner.
jest.setTimeout(30000);

describe('CreateTestFromConversationDrawer', () => {
  beforeEach(() => {
    mockExtraction = EXTRACTED;
    mockCreateBulk.mockReset();
  });

  it('saves the chosen turns as given history with no axe violations', async () => {
    mockCreateBulk.mockResolvedValue({ success: true });
    const onSuccess = jest.fn();
    const { baseElement } = render(
      <CreateTestFromConversationDrawer
        open
        onClose={jest.fn()}
        messages={MESSAGES}
        onSuccess={onSuccess}
      />
    );
    expect(
      await screen.findByRole('radio', { name: /send every turn again/i })
    ).toBeChecked();
    fireEvent.click(
      screen.getByRole('radio', {
        name: /given history, then check the last reply/i,
      })
    );
    expect(await axe(baseElement)).toHaveNoViolations();

    fireEvent.click(screen.getByRole('button', { name: 'Create Test' }));
    await waitFor(() => expect(onSuccess).toHaveBeenCalled());
    const [test] = mockCreateBulk.mock.calls[0][0].tests;
    expect(test.turns[0].reply).toBe('Sure, to what?');
    expect(test.turns[1].expect).toEqual({ response: 'Done.' });
    expect(test.expect.goal).toBe('The address is changed');
    expect(test).toMatchObject({
      requirement: 'Accounts',
      topic: 'Support/Address',
      origin: 'trace',
    });
  });

  it('saves without a requirement when no project requirement fits', async () => {
    mockExtraction = { ...EXTRACTED, requirement: '' };
    mockCreateBulk.mockResolvedValue({ success: true });
    const onSuccess = jest.fn();
    render(
      <CreateTestFromConversationDrawer
        open
        onClose={jest.fn()}
        messages={MESSAGES}
        onSuccess={onSuccess}
      />
    );
    await screen.findByRole('radio', { name: /send every turn again/i });

    fireEvent.click(screen.getByRole('button', { name: 'Create Test' }));
    await waitFor(() => expect(onSuccess).toHaveBeenCalled());
    const [test] = mockCreateBulk.mock.calls[0][0].tests;
    expect(test.requirement).toBeUndefined();
    expect(test.topic).toBe('Support/Address');
  });

  it('starts with the earlier turns given when the source kept them so', async () => {
    render(
      <CreateTestFromConversationDrawer
        open
        onClose={jest.fn()}
        messages={MESSAGES}
        initialKeepAs={KEEP_AS.GIVEN}
      />
    );
    expect(
      await screen.findByRole('radio', {
        name: /given history, then check the last reply/i,
      })
    ).toBeChecked();
  });
});
