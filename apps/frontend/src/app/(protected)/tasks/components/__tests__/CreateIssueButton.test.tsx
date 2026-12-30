import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { axe } from 'jest-axe';
import type { Task } from '@/types/tasks';
import { connectReturnPath } from '@/utils/tool-connect-return';
import CreateIssueButton from '../CreateIssueButton';

const mockTools = jest.fn();
const mockDestinations = jest.fn();
const mockCreateIssue = jest.fn();
const mockStartReconnect = jest.fn();
const mockNavigateTo = jest.fn();
const mockShow = jest.fn();
let mockParams = new URLSearchParams();

const mockProvider = (
  key: string,
  display_name: string,
  actions: string[],
  tokenCreatesIssues = true
) => ({
  key,
  display_name,
  actions,
  auth_methods: [
    { kind: 'oauth2', creates_issues: true },
    { kind: 'api_token', creates_issues: tokenCreatesIssues },
  ],
});

jest.mock('next/navigation', () => ({ useSearchParams: () => mockParams }));
jest.mock('@/hooks/useIsAuthenticated', () => ({
  useIsAuthenticated: () => true,
}));
jest.mock('@/hooks/useToolProviders', () => ({
  useToolProviders: () => ({
    data: [
      mockProvider('linear', 'Linear', ['create_ticket']),
      mockProvider('jira', 'Jira', ['create_ticket']),
      mockProvider('gitlab', 'GitLab', ['create_ticket'], false),
      mockProvider('notion', 'Notion', ['extract']),
    ],
  }),
}));
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: mockShow }),
}));
jest.mock('@/utils/browser-navigation', () => ({
  navigateTo: (url: string) => mockNavigateTo(url),
}));
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getToolsClient: () => ({
      getTools: mockTools,
      getIssueDestinations: mockDestinations,
      createIssue: mockCreateIssue,
      startReconnect: mockStartReconnect,
    }),
  })),
}));

const tool = (id: string, provider: string, extra = {}) => ({
  id,
  name: `Our ${provider}`,
  tool_provider_type: { id: `type-${provider}`, type_value: provider },
  auth_kind: 'api_token',
  ...extra,
});
const TEAMS = {
  label: 'Team',
  destinations: [
    { id: 'team-1', name: 'Support' },
    { id: 'team-2', name: 'Platform' },
  ],
};
const ISSUE = { issue_key: 'RHE-3', issue_url: 'https://linear.app/x' };

function renderButton(metadata?: Record<string, unknown>) {
  const onIssueCreated = jest.fn();
  const task = { id: 'task-1', title: 'T', task_metadata: metadata };
  render(
    <QueryClientProvider client={new QueryClient()}>
      <CreateIssueButton
        task={task as unknown as Task}
        onIssueCreated={onIssueCreated}
      />
    </QueryClientProvider>
  );
  return onIssueCreated;
}

const openDrawer = async () => {
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Create issue' })).toBeEnabled()
  );
  await userEvent.click(screen.getByRole('button', { name: 'Create issue' }));
  return screen.findByRole('dialog', { name: 'Create issue' });
};
const submit = (name: string) => screen.findByRole('button', { name });

beforeEach(() => {
  jest.clearAllMocks();
  sessionStorage.clear();
  mockParams = new URLSearchParams();
  mockTools.mockResolvedValue({
    data: [tool('n', 'notion'), tool('l', 'linear')],
  });
  mockDestinations.mockResolvedValue(TEAMS);
  mockCreateIssue.mockResolvedValue(ISSUE);
});

it('creates the issue in the team the user picks', async () => {
  const onIssueCreated = renderButton();
  const drawer = await openDrawer();
  const team = await screen.findByRole('combobox', { name: 'Team' });
  expect(await submit('Create issue')).toBeDisabled();
  expect(await axe(drawer)).toHaveNoViolations();

  await userEvent.click(team);
  await userEvent.click(screen.getByRole('option', { name: 'Platform' }));
  await userEvent.click(await submit('Create issue'));

  await waitFor(() => expect(onIssueCreated).toHaveBeenCalled());
  expect(mockCreateIssue).toHaveBeenCalledWith('l', {
    task_id: 'task-1',
    destination_id: 'team-2',
  });
  expect(mockShow).toHaveBeenCalledWith('Created RHE-3', {
    severity: 'success',
  });
});

it('needs no choice when there is one place, and shows why it failed', async () => {
  mockTools.mockResolvedValue({ data: [tool('j', 'jira')] });
  mockDestinations.mockResolvedValue({
    label: 'Project',
    destinations: [{ id: 'QA', name: 'QA' }],
  });
  mockCreateIssue.mockRejectedValue(new Error('Permission denied.'));
  const onIssueCreated = renderButton();
  await openDrawer();
  expect(await screen.findByRole('combobox', { name: 'Project' })).toHaveValue(
    'QA'
  );
  await userEvent.click(await submit('Create issue'));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Permission denied.'
  );
  expect(onIssueCreated).not.toHaveBeenCalled();
});

it('asks for write access first, and remembers the way back', async () => {
  mockTools.mockResolvedValue({
    data: [tool('l', 'linear', { needs_write_approval: true })],
  });
  mockDestinations.mockResolvedValue({
    ...TEAMS,
    destinations: TEAMS.destinations.slice(0, 1),
  });
  const url = 'https://mcp.linear.app/authorize?state=s-1';
  mockStartReconnect.mockResolvedValue({ authorize_url: url });
  mockNavigateTo.mockReturnValue(true);
  renderButton();
  await openDrawer();
  await screen.findByRole('combobox', { name: 'Team' });
  await userEvent.click(await submit('Continue to Linear'));

  await waitFor(() => expect(mockNavigateTo).toHaveBeenCalledWith(url));
  expect(mockStartReconnect).toHaveBeenCalledWith('l', { write: true });
  expect(mockCreateIssue).not.toHaveBeenCalled();
  expect(connectReturnPath('s-1')).toBe(
    '/tasks/task-1?create-issue=l&destination=team-1'
  );
  expect(connectReturnPath('another')).toBeNull();
});

it('opens again, with the same choices, after the approval', async () => {
  mockParams = new URLSearchParams('create-issue=l&destination=team-2');
  mockTools.mockResolvedValue({
    data: [tool('j', 'jira'), tool('l', 'linear')],
  });
  renderButton();
  expect(await screen.findByRole('combobox', { name: 'Team' })).toHaveValue(
    'Platform'
  );
  expect(mockDestinations).toHaveBeenCalledWith('l');
});

it.each([
  [{ issue: { ...ISSUE, provider: 'linear' } }, 'Open RHE-3 in Linear'],
  [{ jira_issue: ISSUE }, 'Open RHE-3 in Jira'],
])('opens the issue a task already has', async (metadata, name) => {
  const open = jest.spyOn(window, 'open').mockReturnValue(null);
  renderButton(metadata);
  await userEvent.click(screen.getByRole('button', { name }));
  expect(open).toHaveBeenCalledWith(ISSUE.issue_url, '_blank', 'noopener');
  expect(mockTools).not.toHaveBeenCalled();
});

it('takes a GitLab connection that was approved', async () => {
  mockTools.mockResolvedValue({
    data: [tool('g', 'gitlab', { auth_kind: 'oauth2' })],
  });
  renderButton();
  await openDrawer();
  await screen.findByRole('combobox', { name: 'Team' });
  expect(mockDestinations).toHaveBeenCalledWith('g');
});

it('is off when no connected tool takes issues', async () => {
  // A pasted GitLab token only imports.
  mockTools.mockResolvedValue({
    data: [tool('n', 'notion'), tool('g', 'gitlab')],
  });
  renderButton();
  await waitFor(() => expect(mockTools).toHaveBeenCalled());
  const button = screen.getByRole('button', { name: 'Create issue' });
  expect(button).toBeDisabled();
  await userEvent.hover(button.parentElement as HTMLElement);
  expect(
    await screen.findByText(/Connect Linear, Jira, or GitLab in Tools/)
  ).toBeInTheDocument();
});
