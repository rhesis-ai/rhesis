'use client';

import { useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import {
  Alert,
  Autocomplete,
  MenuItem,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import BaseDrawer from '@/components/common/BaseDrawer';
import { issueToolKeys } from '@/constants/query-keys';
import type { Task } from '@/types/tasks';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { CreatedIssue, Tool } from '@/utils/api-client/interfaces/tool';
import { navigateTo } from '@/utils/browser-navigation';
import { getErrorMessage } from '@/utils/entity-error-handler';
import { returnAfterConnect } from '@/utils/tool-connect-return';

/** In the address after approving write access: the tool, and where to create. */
export const CREATE_ISSUE_PARAM = 'create-issue';
const DESTINATION_PARAM = 'destination';

interface CreateIssueDrawerProps {
  open: boolean;
  task: Task;
  tools: Tool[];
  /** A provider's display name. */
  nameOf: (key?: string) => string | undefined;
  onClose: () => void;
  onCreated: (issue: CreatedIssue) => void;
}

export default function CreateIssueDrawer({
  open,
  task,
  tools,
  nameOf,
  onClose,
  onCreated,
}: CreateIssueDrawerProps) {
  const searchParams = useSearchParams();
  const [toolId, setToolId] = useState<string | null>(
    searchParams.get(CREATE_ISSUE_PARAM)
  );
  const [destinationId, setDestinationId] = useState<string | null>(
    searchParams.get(DESTINATION_PARAM)
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const tool = tools.find(({ id }) => id === toolId) ?? tools[0];
  const provider = nameOf(tool.tool_provider_type?.type_value) ?? tool.name;

  const places = useQuery({
    queryKey: issueToolKeys.destinations(tool.id),
    queryFn: () =>
      new ApiClientFactory().getToolsClient().getIssueDestinations(tool.id),
    enabled: open,
    retry: false,
  });
  const destinations = places.data?.destinations ?? [];
  const label = places.data?.label ?? 'Destination';
  const destination =
    destinations.length === 1
      ? destinations[0]
      : (destinations.find(({ id }) => id === destinationId) ?? null);

  /** Leaves for the provider's approval page, which leads back to this drawer. */
  const approve = async (destinationId: string) => {
    const { authorize_url } = await new ApiClientFactory()
      .getToolsClient()
      .startReconnect(tool.id, { write: true });
    const params = new URLSearchParams({
      [CREATE_ISSUE_PARAM]: tool.id,
      [DESTINATION_PARAM]: destinationId,
    });
    returnAfterConnect(authorize_url, `/tasks/${task.id}?${params}`);
    if (!navigateTo(authorize_url)) {
      throw new Error('The provider sent an address we cannot open.');
    }
  };

  const handleSubmit = async () => {
    if (!destination) return;
    setSaving(true);
    setError(null);
    try {
      if (tool.needs_write_approval) {
        await approve(destination.id);
        return; // Still saving: the browser is leaving this page.
      }
      const created = await new ApiClientFactory()
        .getToolsClient()
        .createIssue(tool.id, {
          task_id: task.id,
          destination_id: destination.id,
        });
      setSaving(false);
      onCreated(created);
    } catch (err) {
      setError(getErrorMessage(err) || 'Failed to create the issue.');
      setSaving(false);
    }
  };

  const problem =
    error ??
    (places.error
      ? getErrorMessage(places.error) || `Could not reach ${provider}.`
      : places.data && destinations.length === 0
        ? `This connection has no ${label.toLowerCase()} to create issues in.`
        : null);

  return (
    <BaseDrawer
      open={open}
      onClose={() => {
        setError(null);
        onClose();
      }}
      title="Create issue"
      onSave={() => void handleSubmit()}
      saveDisabled={!destination}
      saveButtonText={
        tool.needs_write_approval ? `Continue to ${provider}` : 'Create issue'
      }
      loadingText={
        tool.needs_write_approval ? `Opening ${provider}...` : 'Creating...'
      }
      loading={saving}
      error={problem ?? undefined}
    >
      <Stack spacing={3}>
        <Typography color="text.secondary">
          The issue gets this task&apos;s title and description, and a link back
          to it.
        </Typography>
        <TextField
          select
          label="Tool"
          value={tool.id}
          onChange={event => {
            setToolId(event.target.value);
            setDestinationId(null);
            setError(null);
          }}
          disabled={saving}
          fullWidth
        >
          {tools.map(({ id, name }) => (
            <MenuItem key={id} value={id}>
              {name}
            </MenuItem>
          ))}
        </TextField>
        <Autocomplete
          options={destinations}
          value={destination}
          onChange={(_, choice) => setDestinationId(choice?.id ?? null)}
          getOptionLabel={({ name }) => name}
          getOptionKey={({ id }) => id}
          isOptionEqualToValue={(option, value) => option.id === value.id}
          loading={places.isLoading}
          disabled={saving || destinations.length < 2}
          renderInput={params => (
            <TextField
              {...params}
              label={label}
              placeholder={places.isLoading ? 'Loading...' : undefined}
            />
          )}
        />
        {tool.needs_write_approval && (
          <Alert severity="info">
            Rhesis can only read from {provider} so far. Approve write access on{' '}
            {provider}&apos;s page, then come back here to create the issue.
          </Alert>
        )}
      </Stack>
    </BaseDrawer>
  );
}
