'use client';

import * as React from 'react';
import { useSession } from 'next-auth/react';
import Grid from '@mui/material/Grid';
import { Box, Link as MuiLink, TextField, Typography } from '@mui/material';
import BaseFreesoloAutocomplete, {
  AutocompleteOption,
} from '@/components/common/BaseFreesoloAutocomplete';
import ViewField from '@/components/common/ViewField';
import EditableSection from '@/components/common/EditableSection';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { TestDetail, Topic } from '@/utils/api-client/interfaces/tests';
import { formatTopic } from '@/utils/topic-path';
import { useNotifications } from '@/components/common/NotificationContext';
import { useRouter } from 'next/navigation';
import { UUID } from 'crypto';
import { useQuery } from '@tanstack/react-query';
import { requirementKeys, topicKeys } from '@/constants/query-keys';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
import { SECTION_SPACING } from '@/styles/theme-constants';
import NextLink from 'next/link';
import { format } from 'date-fns';
import StatusChip from '@/components/common/StatusChip';
import type { TestExecutionHistoryRow } from '@/components/tests/test-execution-history';

interface TestDetailOption {
  id: UUID;
  name: string;
}

interface MetadataDraft {
  requirement_id: UUID | null;
  requirement_name: string;
  topic_id: UUID | null;
  topic_name: string;
  language_code: string;
}

interface TestMetadataCardProps {
  test: TestDetail;
  /** The test's newest result, from the execution history; undefined while loading. */
  lastRun?: TestExecutionHistoryRow | null;
  onUpdate?: () => void;
}

const DATE_FORMAT = 'd MMM yyyy';
const DATE_TIME_FORMAT = 'd MMM yyyy, HH:mm';

function CreatedBy({ test }: { test: TestDetail }) {
  const date = test.created_at
    ? format(new Date(test.created_at), DATE_FORMAT)
    : null;
  return (
    <ViewField label="Created by">
      <Typography variant="body2" component="span">
        {test.user?.name || '-'}
        {date && (
          <Typography variant="body2" component="span" color="text.secondary">
            {` · ${date}`}
          </Typography>
        )}
      </Typography>
    </ViewField>
  );
}

function LastRun({ row }: { row: TestExecutionHistoryRow | null | undefined }) {
  return (
    <ViewField label="Last run" value={row === null ? 'Not run yet' : '…'}>
      {row ? (
        <Box
          sx={{
            display: 'flex',
            alignItems: 'center',
            gap: 1,
            flexWrap: 'wrap',
          }}
        >
          <MuiLink
            component={NextLink}
            href={`/test-runs/${row.testRunId}`}
            underline="hover"
            variant="body2"
          >
            {row.testRunName}
          </MuiLink>
          <StatusChip status={row.status} label={row.status} size="small" />
          <Typography variant="body2" color="text.secondary">
            {format(new Date(row.executedAt), DATE_TIME_FORMAT)}
          </Typography>
        </Box>
      ) : undefined}
    </ViewField>
  );
}

export default function TestMetadataCard({
  test,
  lastRun,
  onUpdate,
}: TestMetadataCardProps) {
  const router = useRouter();
  const notifications = useNotifications();
  const canEditTest = useCan(Capability.Test.UPDATE);
  const { status } = useSession();

  const apiFactory = React.useMemo(() => new ApiClientFactory(), []);

  const { data: requirementsData } = useQuery({
    queryKey: requirementKeys.list(),
    queryFn: () =>
      apiFactory
        .getRequirementClient()
        .getRequirements({ sort_by: 'name', sort_order: 'asc' }),
    enabled: isAuthenticated(status),
    staleTime: 5 * 60_000,
  });

  const { data: topicsData } = useQuery({
    queryKey: topicKeys.list('Test'),
    queryFn: () =>
      apiFactory
        .getTopicClient()
        .getTopics({ entity_type: 'Test', sort_by: 'name', sort_order: 'asc' }),
    enabled: isAuthenticated(status),
    staleTime: 5 * 60_000,
  });

  const requirements: TestDetailOption[] = React.useMemo(
    () =>
      (requirementsData ?? [])
        .filter((b: { id: UUID; name: string }) => b.id && b.name?.trim())
        .map((b: { id: UUID; name: string }) => ({ id: b.id, name: b.name })),
    [requirementsData]
  );

  const topics: TestDetailOption[] = React.useMemo(
    () =>
      (topicsData ?? []).map((t: Topic) => ({
        id: t.id,
        name: formatTopic(t),
      })),
    [topicsData]
  );

  const initialDraft: MetadataDraft = {
    requirement_id: (test.requirement?.id ?? null) as UUID | null,
    requirement_name: test.requirement?.name ?? '',
    topic_id: (test.topic?.id ?? null) as UUID | null,
    topic_name: formatTopic(test.topic),
    language_code: test.language_code ?? '',
  };

  const handleSave = async (draft: MetadataDraft) => {
    const apiFactory = new ApiClientFactory();
    const testsClient = apiFactory.getTestsClient();
    await testsClient.updateTest(test.id, {
      requirement_id: draft.requirement_id ?? undefined,
      // A typed path with no matching topic is created from its name.
      ...(draft.topic_id
        ? { topic_id: draft.topic_id }
        : draft.topic_name.trim()
          ? { topic: draft.topic_name.trim() }
          : {}),
      language_code: draft.language_code.trim() || null,
    });
    notifications.show('Test details updated', {
      severity: 'success',
      autoHideDuration: 4000,
    });
    onUpdate?.();
    router.refresh();
  };

  return (
    <EditableSection
      editable={canEditTest}
      title="Test details"
      initialValue={initialDraft}
      onSave={handleSave}
    >
      {({ draft, setDraft, isEditing }) => (
        <Grid
          container
          columnSpacing={isEditing ? 2 : '30px'}
          rowSpacing={SECTION_SPACING.betweenFields}
        >
          <Grid size={{ xs: 12, sm: 6, md: 4 }}>
            {isEditing ? (
              <BaseFreesoloAutocomplete
                options={requirements}
                value={draft.requirement_name}
                onChange={(val: AutocompleteOption | string | null) => {
                  if (val && typeof val === 'object') {
                    setDraft(d => ({
                      ...d,
                      requirement_id: val.id,
                      requirement_name: val.name,
                    }));
                  } else if (typeof val === 'string') {
                    const match = requirements.find(b => b.name === val);
                    setDraft(d => ({
                      ...d,
                      requirement_id: match?.id ?? null,
                      requirement_name: val,
                    }));
                  } else {
                    setDraft(d => ({
                      ...d,
                      requirement_id: null,
                      requirement_name: '',
                    }));
                  }
                }}
                label="Requirement"
                popperWidth="100%"
              />
            ) : (
              <ViewField label="Requirement" value={draft.requirement_name} />
            )}
          </Grid>

          <Grid size={{ xs: 12, sm: 6, md: 4 }}>
            {isEditing ? (
              <BaseFreesoloAutocomplete
                options={topics}
                value={draft.topic_name}
                onChange={(val: AutocompleteOption | string | null) => {
                  if (val && typeof val === 'object') {
                    setDraft(d => ({
                      ...d,
                      topic_id: val.id,
                      topic_name: val.name,
                    }));
                  } else if (typeof val === 'string') {
                    const match = topics.find(t => t.name === formatTopic(val));
                    setDraft(d => ({
                      ...d,
                      topic_id: match?.id ?? null,
                      topic_name: val,
                    }));
                  } else {
                    setDraft(d => ({ ...d, topic_id: null, topic_name: '' }));
                  }
                }}
                label="Topic"
                popperWidth="100%"
              />
            ) : (
              <ViewField label="Topic" value={draft.topic_name} />
            )}
          </Grid>

          <Grid size={{ xs: 12, sm: 6, md: 4 }}>
            {isEditing ? (
              <TextField
                fullWidth
                label="Language"
                value={draft.language_code}
                onChange={e =>
                  setDraft(d => ({ ...d, language_code: e.target.value }))
                }
                variant="outlined"
              />
            ) : (
              <ViewField label="Language" value={draft.language_code} />
            )}
          </Grid>

          {!isEditing && (
            <>
              <Grid size={{ xs: 12, sm: 6, md: 4 }}>
                <CreatedBy test={test} />
              </Grid>
              <Grid size={{ xs: 12, sm: 6, md: 8 }}>
                <LastRun row={lastRun} />
              </Grid>
            </>
          )}
        </Grid>
      )}
    </EditableSection>
  );
}
