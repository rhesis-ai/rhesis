'use client';

import { useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import AddTaskIcon from '@mui/icons-material/AddTask';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import { Fab, FabGroup } from '@/components/common/Fab';
import { useNotifications } from '@/components/common/NotificationContext';
import { issueToolKeys } from '@/constants/query-keys';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import { useToolProviders } from '@/hooks/useToolProviders';
import type { Task } from '@/types/tasks';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { ToolAction } from '@/utils/api-client/interfaces/tool-provider';
import CreateIssueDrawer, { CREATE_ISSUE_PARAM } from './CreateIssueDrawer';

const JIRA = 'jira';

interface TaskIssue {
  issue_key: string;
  issue_url: string;
  provider?: string;
}

/** The task's issue; `jira_issue` is where tasks kept it before other tools could. */
function issueOf(task: Task): TaskIssue | undefined {
  const { issue, jira_issue: jiraIssue } = task.task_metadata ?? {};
  if (issue) return issue as TaskIssue;
  return jiraIssue
    ? { ...(jiraIssue as TaskIssue), provider: JIRA }
    : undefined;
}

interface CreateIssueButtonProps {
  task: Task;
  onIssueCreated: () => void;
}

/** Creates an issue from the task in a connected tool, or opens the one it has. */
export default function CreateIssueButton({
  task,
  onIssueCreated,
}: CreateIssueButtonProps) {
  const searchParams = useSearchParams();
  const { show } = useNotifications();
  const issue = issueOf(task);
  // Set when the user comes back from approving write access.
  const [open, setOpen] = useState(searchParams.has(CREATE_ISSUE_PARAM));

  const { data: providers = [] } = useToolProviders();
  const isAuthenticated = useIsAuthenticated();
  const { data: allTools = [], isLoading } = useQuery({
    queryKey: issueToolKeys.tools(),
    queryFn: async () =>
      (await new ApiClientFactory().getToolsClient().getTools({ limit: 100 }))
        .data,
    enabled: isAuthenticated && !issue,
  });

  const issueProviders = providers.filter(provider =>
    provider.actions.includes(ToolAction.CREATE_TICKET)
  );
  const nameOf = (key?: string) =>
    providers.find(provider => provider.key === key)?.display_name;

  if (issue) {
    const place = nameOf(issue.provider) ?? 'its tool';
    return (
      <FabGroup>
        <Fab
          icon={<OpenInNewIcon />}
          tooltip={`Open ${issue.issue_key} in ${place}`}
          aria-label={`Open ${issue.issue_key} in ${place}`}
          onClick={() => window.open(issue.issue_url, '_blank', 'noopener')}
        />
      </FabGroup>
    );
  }

  const tools = allTools.filter(tool =>
    issueProviders.some(
      provider =>
        provider.key === tool.tool_provider_type?.type_value &&
        provider.auth_methods.some(
          method =>
            method.kind === tool.auth_kind && method.creates_issues !== false
        )
    )
  );
  const none = !isLoading && tools.length === 0;
  const names = issueProviders.map(provider => provider.display_name);

  return (
    <>
      <FabGroup>
        <Fab
          icon={<AddTaskIcon />}
          tooltip={
            none
              ? `Connect ${new Intl.ListFormat('en', { type: 'disjunction' }).format(names)} in Tools to create issues from this task`
              : 'Create issue'
          }
          aria-label="Create issue"
          onClick={() => setOpen(true)}
          disabled={none}
          loading={isLoading}
        />
      </FabGroup>
      {tools.length > 0 && (
        <CreateIssueDrawer
          open={open}
          task={task}
          tools={tools}
          nameOf={nameOf}
          onClose={() => setOpen(false)}
          onCreated={created => {
            setOpen(false);
            show(`Created ${created.issue_key}`, { severity: 'success' });
            onIssueCreated();
          }}
        />
      )}
    </>
  );
}
