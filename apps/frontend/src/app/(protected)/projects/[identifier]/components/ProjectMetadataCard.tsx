'use client';

import * as React from 'react';
import { useCallback, useMemo, useState } from 'react';
import Grid from '@mui/material/Grid';
import {
  Avatar,
  Box,
  FormControl,
  IconButton,
  InputLabel,
  ListItemAvatar,
  ListItemText,
  MenuItem,
  Select,
  Tooltip,
  Typography,
} from '@mui/material';
import type { SxProps, Theme } from '@mui/material/styles';
import CheckIcon from '@mui/icons-material/Check';
import ContentCopyIcon from '@mui/icons-material/ContentCopy';
import PersonIcon from '@mui/icons-material/Person';
import EditableField from '@/components/common/EditableField';
import ViewField from '@/components/common/ViewField';
import EditableSection from '@/components/common/EditableSection';
import {
  editableOutlinedFieldSx,
  readOnlyOutlinedFieldSx,
} from '@/components/common/drawerFormFieldSx';
import { SECTION_GRID, rem } from '@/styles/theme-constants';
import { Project } from '@/utils/api-client/interfaces/project';
import { User } from '@/utils/api-client/interfaces/user';
import { useUsers } from '@/hooks/useLookups';
import {
  getProjectIconComponent,
  PROJECT_ICON_OPTIONS,
} from '@/components/common/ProjectIcons';
import { AVATAR_SIZES } from '@/constants/avatar-sizes';

const readOnlySelectSx: SxProps<Theme> = [
  readOnlyOutlinedFieldSx as Record<string, unknown>,
  { '& .MuiSelect-icon': { display: 'none' }, pointerEvents: 'none' },
];

interface MetadataDraft {
  name: string;
  description: string;
  is_active: boolean;
  owner_id: string;
  icon: string;
}

interface ProjectMetadataCardProps {
  project: Project;
  onSave: (updatedProject: Partial<Project>) => Promise<boolean>;
  editable?: boolean;
}

function IconOption({ name, label }: { name: string; label: string }) {
  const Icon = getProjectIconComponent(name);
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
      <Box component={Icon} aria-hidden sx={{ fontSize: rem(20) }} />
      <Typography variant="body2">{label}</Typography>
    </Box>
  );
}

function getUserDisplayName(user: User): string {
  if (user.name) return user.name;
  const parts = [user.given_name, user.family_name].filter(Boolean);
  return parts.length > 0 ? parts.join(' ') : user.email;
}

export default function ProjectMetadataCard({
  project,
  onSave,
  editable,
}: ProjectMetadataCardProps) {
  const { data: users = [] } = useUsers();

  const initialDraft: MetadataDraft = useMemo(
    () => ({
      name: project.name,
      description: project.description ?? '',
      is_active: project.is_active ?? true,
      owner_id: String(project.owner?.id ?? project.owner_id ?? ''),
      // An unknown or legacy icon shows (and saves) as the default.
      icon: PROJECT_ICON_OPTIONS.some(o => o.name === project.icon)
        ? (project.icon as string)
        : 'SmartToy',
    }),
    [project]
  );

  const [copied, setCopied] = useState(false);
  const statusLabelId = React.useId();
  const ownerLabelId = React.useId();
  const iconLabelId = React.useId();

  const handleCopyId = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(project.id);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      /* clipboard not available */
    }
  }, [project.id]);

  // Returning the result keeps the card in edit mode when the update fails.
  const handleSave = (draft: MetadataDraft) =>
    onSave({
      name: draft.name.trim(),
      description: draft.description,
      is_active: draft.is_active,
      owner_id: draft.owner_id || undefined,
      icon: draft.icon,
    });

  const ownerFromProject =
    project.owner?.name || project.owner?.email || 'Not assigned';

  return (
    <EditableSection
      title="Project details"
      initialValue={initialDraft}
      onSave={handleSave}
      editable={editable}
    >
      {({ draft, setDraft, isEditing }) => {
        const selectedOwner = users.find(u => u.id === draft.owner_id);
        const ownerName = selectedOwner
          ? getUserDisplayName(selectedOwner)
          : ownerFromProject;
        const ownerPicture =
          selectedOwner?.picture ?? project.owner?.picture ?? undefined;

        return (
          <Grid
            container
            columnSpacing={SECTION_GRID.columnSpacing}
            rowSpacing={SECTION_GRID.rowSpacing}
            alignItems="flex-start"
          >
            <Grid size={12}>
              <ViewField
                label="Project ID"
                helperText="Used for API integrations and support requests"
                bgcolor="transparent"
              >
                <Box
                  sx={{
                    fontFamily: 'monospace',
                    fontSize: (theme: Theme) => theme.typography.body2.fontSize,
                    letterSpacing: '0.01em',
                    color: (theme: Theme) => theme.palette.greyscale.body,
                    display: 'flex',
                    alignItems: 'center',
                    gap: 0.5,
                  }}
                >
                  {project.id}
                  <Tooltip title={copied ? 'Copied' : 'Copy'}>
                    <IconButton
                      size="small"
                      onClick={handleCopyId}
                      aria-label="Copy project ID"
                      sx={{ ml: 0.5 }}
                    >
                      {copied ? (
                        <CheckIcon fontSize="inherit" />
                      ) : (
                        <ContentCopyIcon fontSize="inherit" />
                      )}
                    </IconButton>
                  </Tooltip>
                </Box>
              </ViewField>
            </Grid>

            <Grid size={{ xs: 12, sm: 6, md: 3 }}>
              <EditableField
                fullWidth
                editing={isEditing}
                label="Name"
                value={draft.name}
                onChange={e => setDraft(d => ({ ...d, name: e.target.value }))}
                required={isEditing}
              />
            </Grid>

            <Grid size={{ xs: 12, sm: 6, md: 3 }}>
              <FormControl
                fullWidth
                sx={isEditing ? editableOutlinedFieldSx : readOnlySelectSx}
              >
                <InputLabel id={iconLabelId}>Icon</InputLabel>
                <Select
                  labelId={iconLabelId}
                  value={draft.icon}
                  label="Icon"
                  onChange={e =>
                    setDraft(d => ({ ...d, icon: e.target.value }))
                  }
                  readOnly={!isEditing}
                  tabIndex={isEditing ? undefined : -1}
                  renderValue={selected => {
                    const option = PROJECT_ICON_OPTIONS.find(
                      o => o.name === selected
                    );
                    return (
                      <IconOption
                        name={selected}
                        label={option?.label ?? selected}
                      />
                    );
                  }}
                >
                  {PROJECT_ICON_OPTIONS.map(option => (
                    <MenuItem key={option.name} value={option.name}>
                      <IconOption name={option.name} label={option.label} />
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Grid>

            <Grid size={{ xs: 12, sm: 6, md: 3 }}>
              <FormControl
                fullWidth
                sx={isEditing ? editableOutlinedFieldSx : readOnlySelectSx}
              >
                <InputLabel id={statusLabelId}>Status</InputLabel>
                <Select
                  labelId={statusLabelId}
                  value={draft.is_active ? 'active' : 'inactive'}
                  label="Status"
                  onChange={e =>
                    setDraft(d => ({
                      ...d,
                      is_active: e.target.value === 'active',
                    }))
                  }
                  readOnly={!isEditing}
                  tabIndex={isEditing ? undefined : -1}
                >
                  <MenuItem value="active">Active</MenuItem>
                  <MenuItem value="inactive">Inactive</MenuItem>
                </Select>
              </FormControl>
            </Grid>

            <Grid size={{ xs: 12, sm: 6, md: 3 }}>
              <FormControl
                fullWidth
                sx={isEditing ? editableOutlinedFieldSx : readOnlySelectSx}
              >
                <InputLabel shrink id={ownerLabelId}>
                  Owner
                </InputLabel>
                <Select
                  labelId={ownerLabelId}
                  displayEmpty
                  notched
                  value={draft.owner_id}
                  label="Owner"
                  onChange={e =>
                    setDraft(d => ({ ...d, owner_id: e.target.value }))
                  }
                  readOnly={!isEditing}
                  tabIndex={isEditing ? undefined : -1}
                  renderValue={selected => {
                    const user = users.find(u => u.id === selected);
                    const displayName = user
                      ? getUserDisplayName(user)
                      : ownerName;
                    const picture = user?.picture ?? ownerPicture;
                    return (
                      <Box
                        sx={{ display: 'flex', alignItems: 'center', gap: 1 }}
                      >
                        <Avatar
                          src={picture}
                          alt={displayName}
                          sx={{
                            width: rem(AVATAR_SIZES.SMALL),
                            height: rem(AVATAR_SIZES.SMALL),
                          }}
                        >
                          <PersonIcon fontSize="small" />
                        </Avatar>
                        <Typography variant="body2">{displayName}</Typography>
                      </Box>
                    );
                  }}
                >
                  {users.map(user => (
                    <MenuItem key={user.id} value={user.id}>
                      <ListItemAvatar>
                        <Avatar
                          src={user.picture}
                          alt={getUserDisplayName(user)}
                          sx={{
                            width: rem(AVATAR_SIZES.MEDIUM),
                            height: rem(AVATAR_SIZES.MEDIUM),
                          }}
                        >
                          <PersonIcon fontSize="small" />
                        </Avatar>
                      </ListItemAvatar>
                      <ListItemText
                        primary={getUserDisplayName(user)}
                        secondary={user.email}
                      />
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Grid>

            <Grid size={12}>
              <EditableField
                fullWidth
                editing={isEditing}
                label="Description"
                value={
                  isEditing
                    ? draft.description
                    : draft.description || 'No description provided'
                }
                onChange={e =>
                  setDraft(d => ({ ...d, description: e.target.value }))
                }
                multiline
                minRows={3}
              />
            </Grid>
          </Grid>
        );
      }}
    </EditableSection>
  );
}
