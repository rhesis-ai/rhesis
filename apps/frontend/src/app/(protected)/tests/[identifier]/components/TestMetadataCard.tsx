'use client';

import * as React from 'react';
import { useSession } from 'next-auth/react';
import Grid from '@mui/material/Grid';
import { MenuItem, TextField } from '@mui/material';
import BaseFreesoloAutocomplete, {
  AutocompleteOption,
} from '@/components/common/BaseFreesoloAutocomplete';
import ViewField from '@/components/common/ViewField';
import EditableSection from '@/components/common/EditableSection';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { TestDetail } from '@/utils/api-client/interfaces/tests';
import { useNotifications } from '@/components/common/NotificationContext';
import { useRouter } from 'next/navigation';
import { UUID } from 'crypto';
import { useQuery } from '@tanstack/react-query';
import {
  requirementKeys,
  topicKeys,
  categoryKeys,
} from '@/constants/query-keys';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
import { SECTION_SPACING } from '@/styles/theme-constants';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';
import { FACET_LABELS } from '@/constants/test-facets';
import { specOfTest } from '@/utils/api-client/test-spec-api';
import { facetOf } from '@/utils/test-spec';

interface TestDetailOption {
  id: UUID;
  name: string;
}

interface MetadataDraft {
  requirement_id: UUID | null;
  requirement_name: string;
  topic_id: UUID | null;
  topic_name: string;
  category_id: UUID | null;
  category_name: string;
  priority: number;
}

function priorityLabel(n: number): string {
  switch (n) {
    case 0:
      return 'Low';
    case 2:
      return 'High';
    case 3:
      return 'Urgent';
    default:
      return 'Medium';
  }
}

interface TestMetadataCardProps {
  test: TestDetail;
  onUpdate?: () => void;
}

export default function TestMetadataCard({
  test,
  onUpdate,
}: TestMetadataCardProps) {
  const router = useRouter();
  const notifications = useNotifications();
  const canEditTest = useCan(Capability.Test.UPDATE);
  const spec = specOfTest(test);
  // A written turn count says how much is scripted; a simulation may add more.
  const runsAs = spec.turns.length
    ? `${FACET_LABELS[facetOf(spec)]}, ${SPEC_COPY.TURN_COUNT(spec.turns.length)}`
    : FACET_LABELS[facetOf(spec)];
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

  const { data: categoriesData } = useQuery({
    queryKey: categoryKeys.list('Test'),
    queryFn: () =>
      apiFactory.getCategoryClient().getCategories({
        entity_type: 'Test',
        sort_by: 'name',
        sort_order: 'asc',
      }),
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
      (topicsData ?? []).map((t: { id: UUID; name: string }) => ({
        id: t.id,
        name: t.name,
      })),
    [topicsData]
  );

  const categories: TestDetailOption[] = React.useMemo(
    () =>
      (categoriesData ?? []).map((c: { id: UUID; name: string }) => ({
        id: c.id,
        name: c.name,
      })),
    [categoriesData]
  );

  const initialDraft: MetadataDraft = {
    requirement_id: (test.requirement?.id ?? null) as UUID | null,
    requirement_name: test.requirement?.name ?? '',
    topic_id: (test.topic?.id ?? null) as UUID | null,
    topic_name: test.topic?.name ?? '',
    category_id: (test.category?.id ?? null) as UUID | null,
    category_name: test.category?.name ?? '',
    priority: test.priority ?? 1,
  };

  const handleSave = async (draft: MetadataDraft) => {
    const apiFactory = new ApiClientFactory();
    const testsClient = apiFactory.getTestsClient();
    await testsClient.updateTest(test.id, {
      requirement_id: draft.requirement_id ?? undefined,
      topic_id: draft.topic_id ?? undefined,
      category_id: draft.category_id ?? undefined,
      priority: draft.priority,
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
          {/* Row 1: Requirement, Type, Topic, Category */}
          <Grid size={{ xs: 12, sm: 6, md: 3 }}>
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

          <Grid size={{ xs: 12, sm: 6, md: 3 }}>
            {isEditing ? (
              <TextField
                fullWidth
                label={SPEC_COPY.RUNS_AS}
                value={runsAs}
                variant="outlined"
                disabled
              />
            ) : (
              <ViewField label={SPEC_COPY.RUNS_AS} value={runsAs} />
            )}
          </Grid>

          <Grid size={{ xs: 12, sm: 6, md: 6 }}>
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
                    const match = topics.find(t => t.name === val);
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

          <Grid size={{ xs: 12, sm: 6, md: 6 }}>
            {isEditing ? (
              <BaseFreesoloAutocomplete
                options={categories}
                value={draft.category_name}
                onChange={(val: AutocompleteOption | string | null) => {
                  if (val && typeof val === 'object') {
                    setDraft(d => ({
                      ...d,
                      category_id: val.id,
                      category_name: val.name,
                    }));
                  } else if (typeof val === 'string') {
                    const match = categories.find(c => c.name === val);
                    setDraft(d => ({
                      ...d,
                      category_id: match?.id ?? null,
                      category_name: val,
                    }));
                  } else {
                    setDraft(d => ({
                      ...d,
                      category_id: null,
                      category_name: '',
                    }));
                  }
                }}
                label="Category"
                popperWidth="100%"
              />
            ) : (
              <ViewField label="Category" value={draft.category_name} />
            )}
          </Grid>

          <Grid size={{ xs: 12, sm: 6 }}>
            {isEditing ? (
              <TextField
                select
                fullWidth
                label="Priority"
                value={draft.priority}
                onChange={e =>
                  setDraft(d => ({ ...d, priority: Number(e.target.value) }))
                }
                variant="outlined"
              >
                {[0, 1, 2, 3].map(v => (
                  <MenuItem key={v} value={v}>
                    {priorityLabel(v)}
                  </MenuItem>
                ))}
              </TextField>
            ) : (
              <ViewField
                label="Priority"
                value={priorityLabel(draft.priority)}
              />
            )}
          </Grid>
        </Grid>
      )}
    </EditableSection>
  );
}
