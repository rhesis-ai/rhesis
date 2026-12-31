'use client';

import React, { useMemo } from 'react';
import Link from 'next/link';
import {
  Box,
  Link as MuiLink,
  MenuItem,
  Stack,
  TextField,
} from '@mui/material';
import ViewField from '@/components/common/ViewField';
import { drawerOutlinedFieldSx } from '@/components/common/drawerFormFieldSx';
import { useNotifications } from '@/components/common/NotificationContext';
import RequirementAutocomplete from '@/components/requirements/RequirementAutocomplete';
import EditableSectionCard from '@/components/common/EditableSection';
import TagsField from '@/components/common/TagsField';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import type {
  RequirementOption,
  RequirementWithMetrics,
} from '@/utils/api-client/interfaces/requirement';
import { EntityType, type Tag } from '@/utils/api-client/interfaces/tag';
import { RequirementClient } from '@/utils/api-client/requirement-client';
import { TagsClient } from '@/utils/api-client/tags-client';
import type { UUID } from 'crypto';
import { SECTION_SPACING } from '@/styles/theme-constants';
import { useRequirementImpacts } from '../../components/requirement-lookups';
import RequirementSourcesCard from './RequirementSourcesCard';
import { useRequirementActions } from './useRequirementActions';

interface RequirementBasicInfoProps {
  requirement: RequirementWithMetrics;
  onUpdated: (updated: RequirementWithMetrics) => void;
}

const normalizeTag = (s: string) => s.trim().toLowerCase();

/** What General Information edits in place. */
interface GeneralDraft {
  name: string;
  description: string;
  impactId: string;
  parent: RequirementOption | null;
}

export default function RequirementBasicInfo({
  requirement,
  onUpdated,
}: RequirementBasicInfoProps) {
  const canEdit = useCan(Capability.Requirement.UPDATE);
  const wordingInFile = Boolean(requirement.kept_in_file);
  const notifications = useNotifications();
  const { data: impactOptions = [] } = useRequirementImpacts(canEdit);
  const hasChildren = (requirement.children_count ?? 0) > 0;

  const requirementId = requirement.id as UUID;
  const { refresh } = useRequirementActions(requirementId, onUpdated);
  const tags = useMemo(() => requirement.tags ?? [], [requirement.tags]);
  const tagNames = useMemo(() => tags.map((t: Tag) => t.name), [tags]);

  const syncTags = async (nextNames: string[]) => {
    const tagsClient = new TagsClient();
    const initialTagMap = new Map(tags.map(t => [normalizeTag(t.name), t]));
    const nextNorm = new Set(
      nextNames.map(normalizeTag).filter(s => s.length > 0)
    );
    const toRemove = tags.filter(t => !nextNorm.has(normalizeTag(t.name)));
    const toAdd = nextNames
      .map(n => n.trim())
      .filter(n => n.length > 0 && !initialTagMap.has(normalizeTag(n)));

    await Promise.all(
      toRemove.map(tag =>
        tagsClient.removeTagFromEntity(
          EntityType.REQUIREMENT,
          requirementId,
          tag.id as UUID
        )
      )
    );
    await Promise.all(
      toAdd.map(tagName =>
        tagsClient.assignTagToEntity(EntityType.REQUIREMENT, requirementId, {
          name: tagName,
          organization_id: requirement.organization_id,
          ...(requirement.user_id ? { user_id: requirement.user_id } : {}),
        })
      )
    );
  };

  const generalDraft: GeneralDraft = {
    name: requirement.name,
    description: requirement.description ?? '',
    impactId: String(requirement.impact_id ?? requirement.impact?.id ?? ''),
    parent: requirement.parent
      ? { id: requirement.parent.id, name: requirement.parent.name }
      : null,
  };

  // Returning false keeps the card in edit mode, the draft intact.
  const saveGeneral = async (draft: GeneralDraft) => {
    if (!draft.name.trim()) {
      notifications.show('Name is required', { severity: 'error' });
      return false;
    }
    try {
      await new RequirementClient().updateRequirement(requirementId, {
        name: draft.name.trim(),
        description: draft.description.trim() || null,
        impact_id: (draft.impactId || null) as UUID | null,
        parent_id: draft.parent ? (draft.parent.id as UUID) : null,
      });
      await refresh();
      return true;
    } catch {
      notifications.show('Failed to save. Please try again.', {
        severity: 'error',
      });
      return false;
    }
  };

  return (
    <>
      <Box>
        {/* Section cards below carry their own bottom margin; this gives
            General Information the same, so every gap matches. */}
        <Box sx={{ mb: 3 }}>
          <EditableSectionCard
            editable={canEdit}
            title="General Information"
            initialValue={generalDraft}
            onSave={saveGeneral}
            isDirty={(draft, initial) =>
              draft.name !== initial.name ||
              draft.description !== initial.description ||
              draft.impactId !== initial.impactId ||
              String(draft.parent?.id ?? '') !==
                String(initial.parent?.id ?? '')
            }
          >
            {({ draft, setDraft, isEditing }) =>
              isEditing ? (
                <Stack spacing={SECTION_SPACING.betweenFields}>
                  <TextField
                    label="Name"
                    value={draft.name}
                    onChange={e =>
                      setDraft(d => ({ ...d, name: e.target.value }))
                    }
                    required
                    disabled={wordingInFile}
                    fullWidth
                    sx={drawerOutlinedFieldSx}
                  />
                  <TextField
                    label="Description"
                    value={draft.description}
                    onChange={e =>
                      setDraft(d => ({ ...d, description: e.target.value }))
                    }
                    multiline
                    disabled={wordingInFile}
                    minRows={3}
                    fullWidth
                  />
                  <TextField
                    select
                    label="Impact"
                    value={draft.impactId}
                    onChange={e =>
                      setDraft(d => ({ ...d, impactId: e.target.value }))
                    }
                    helperText="What it costs if the assistant gets this wrong. If several apply, pick the worst"
                    fullWidth
                    sx={drawerOutlinedFieldSx}
                  >
                    <MenuItem value="">None</MenuItem>
                    {impactOptions.map(option => (
                      <MenuItem key={option.id} value={String(option.id)}>
                        {option.type_value}
                      </MenuItem>
                    ))}
                  </TextField>
                  <RequirementAutocomplete
                    label="Parent requirement"
                    value={draft.parent}
                    onChange={parent => setDraft(d => ({ ...d, parent }))}
                    excludeIds={[String(requirementId)]}
                    topLevelOnly
                    helperText={
                      hasChildren
                        ? 'It has its own children, so it stays at the top level'
                        : 'Group this requirement under a broader one'
                    }
                    disabled={hasChildren}
                    sx={drawerOutlinedFieldSx}
                  />
                </Stack>
              ) : (
                <Stack spacing={SECTION_SPACING.betweenFields}>
                  <ViewField label="Name" value={requirement.name} />
                  <ViewField
                    label="Description"
                    value={requirement.description || undefined}
                    multiline
                  />
                  <ViewField
                    label="Impact"
                    value={requirement.impact?.type_value}
                  />
                  {requirement.parent ? (
                    <ViewField label="Parent requirement">
                      <MuiLink
                        component={Link}
                        href={`/requirements/${requirement.parent.id}`}
                        underline="hover"
                      >
                        {requirement.parent.name}
                      </MuiLink>
                    </ViewField>
                  ) : (
                    <ViewField label="Parent requirement" />
                  )}
                </Stack>
              )
            }
          </EditableSectionCard>
        </Box>

        <RequirementSourcesCard
          requirement={requirement}
          editable={canEdit}
          onChanged={refresh}
        />

        <EditableSectionCard
          editable={canEdit}
          title="Tags"
          initialValue={{ tagNames }}
          onSave={async draft => {
            await syncTags(draft.tagNames);
            await refresh();
          }}
          isDirty={(draft, initial) =>
            JSON.stringify(draft.tagNames.slice().sort()) !==
            JSON.stringify(initial.tagNames.slice().sort())
          }
        >
          {({ draft, setDraft, isEditing: isTagsEditing }) => (
            <TagsField
              tagNames={draft.tagNames}
              isEditing={isTagsEditing}
              onChange={names => setDraft(d => ({ ...d, tagNames: names }))}
              helperText="These tags help categorize and find this requirement"
              emptyLabel="No tags"
            />
          )}
        </EditableSectionCard>
      </Box>
    </>
  );
}
