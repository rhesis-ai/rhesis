'use client';

import * as React from 'react';
import { useSession } from 'next-auth/react';
import Grid from '@mui/material/Grid';
import { TextField } from '@mui/material';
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
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';
import { facetLabel } from '@/constants/test-facets';
import { specOfTest } from '@/utils/api-client/test-spec-api';
import { isGiven } from '@/utils/test-spec';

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
  // How many written turns are sent; a simulation may add more, given history counts none.
  const sentTurns = spec.turns.filter(turn => !isGiven(turn)).length;
  const runsAs = sentTurns
    ? `${facetLabel(spec)}, ${SPEC_COPY.TURN_COUNT(sentTurns)}`
    : facetLabel(spec);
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
          {/* Row 1: Requirement, Type, Topic, Language */}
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

          <Grid size={{ xs: 12, sm: 6, md: 6 }}>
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
        </Grid>
      )}
    </EditableSection>
  );
}
