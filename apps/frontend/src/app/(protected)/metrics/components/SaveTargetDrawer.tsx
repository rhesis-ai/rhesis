'use client';

import * as React from 'react';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import TextField from '@mui/material/TextField';
import Typography from '@mui/material/Typography';
import BookmarkBorderIcon from '@mui/icons-material/BookmarkBorder';
import BaseDrawer from '@/components/common/BaseDrawer';
import {
  drawerFieldsSx,
  drawerOutlinedFieldSx,
} from '@/components/common/drawerFormFieldSx';
import { useNotifications } from '@/components/common/NotificationContext';
import {
  useRefreshSavedTargets,
  useSavedTargetsProjectId,
} from '@/hooks/useSavedTargets';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { MetricTarget } from '@/utils/api-client/interfaces/metric';
import type { SavedTargetSaved } from '@/utils/api-client/interfaces/saved-target';
import { getApiErrorMessage } from '@/utils/error-utils';
import { targetDefinition } from '@/utils/metric-target-draft';
import { BORDER_RADIUS } from '@/styles/theme-constants';
import TargetSummaryText from '@/app/(protected)/metrics/components/TargetSummaryText';

/** The longest name and description the API takes. */
export const NAME_MAX_LENGTH = 200;
const DESCRIPTION_MAX_LENGTH = 2000;

interface SaveTargetDrawerProps {
  open: boolean;
  onClose: () => void;
  /** The target to save; its pass rule is left out. */
  target: MetricTarget | null;
  /** What it picks, in words, as the preview says it. */
  summary: string | null;
  /** The API's suggestion for its name. */
  suggestedName?: string | null;
  /** A description it was read from, kept with it. */
  description?: string | null;
  /** Told the saved target once it is stored. */
  onSaved: (saved: SavedTargetSaved) => void;
  /** What happens after saving, said under the fields. */
  afterSave?: string;
}

/**
 * "Save as a target": a name unique in the project, an optional description
 * and what it picks. Other metrics can then use it, and an edit to it changes
 * what all of them judge.
 */
export default function SaveTargetDrawer({
  open,
  onClose,
  target,
  summary,
  suggestedName,
  description,
  onSaved,
  afterSave = 'This metric will use the saved target.',
}: SaveTargetDrawerProps) {
  const notifications = useNotifications();
  const refresh = useRefreshSavedTargets();
  const projectId = useSavedTargetsProjectId();
  const [name, setName] = React.useState('');
  const [text, setText] = React.useState('');
  const [error, setError] = React.useState<string | null>(null);
  const [saving, setSaving] = React.useState(false);
  const nameRef = React.useRef<HTMLInputElement>(null);

  // Each opening starts from the suggestion and the description given; a
  // suggestion that arrives later fills the name only while it is untouched.
  const touched = React.useRef(false);
  React.useEffect(() => {
    if (!open) return;
    touched.current = false;
    setName(suggestedName ?? '');
    setText(description ?? '');
    setError(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only on opening
  }, [open]);
  React.useEffect(() => {
    if (open && suggestedName && !touched.current) setName(suggestedName);
  }, [open, suggestedName]);

  const save = async () => {
    if (!target) return;
    setSaving(true);
    setError(null);
    try {
      const saved = await new ApiClientFactory(
        undefined,
        projectId || undefined
      )
        .getSavedTargetsClient()
        .createSavedTarget({
          name: name.trim(),
          description: text.trim() || null,
          target: targetDefinition(target),
        });
      await refresh();
      notifications.show(`Saved “${saved.name}” as a target.`, {
        severity: 'success',
        autoHideDuration: 4000,
      });
      onSaved(saved);
      onClose();
    } catch (e) {
      setError(getApiErrorMessage(e, 'Failed to save the target'));
      nameRef.current?.focus();
    } finally {
      setSaving(false);
    }
  };

  return (
    <BaseDrawer
      open={open}
      onClose={onClose}
      title="Save as a target"
      titleIcon={<BookmarkBorderIcon />}
      onSave={save}
      saveDisabled={!target || !name.trim()}
      loading={saving}
      saveButtonText="Save target"
    >
      <Box sx={drawerFieldsSx} data-testid="save-target-drawer">
        <Box
          sx={{ p: 2, bgcolor: 'action.hover', borderRadius: BORDER_RADIUS.sm }}
          aria-live="polite"
          data-testid="save-target-summary"
        >
          <Typography variant="body2">
            {summary ? (
              <>
                Judges <TargetSummaryText summary={summary} />.
              </>
            ) : (
              'The summary appears with the preview.'
            )}
          </Typography>
        </Box>
        <TextField
          fullWidth
          required
          label="Name"
          value={name}
          onChange={e => {
            touched.current = true;
            setName(e.target.value);
          }}
          inputRef={nameRef}
          error={!!error}
          helperText={error ?? 'Names are unique in this project.'}
          slotProps={{ htmlInput: { maxLength: NAME_MAX_LENGTH } }}
          data-testid="save-target-name"
          // eslint-disable-next-line jsx-a11y/no-autofocus -- the user just opened this form
          autoFocus
          sx={drawerOutlinedFieldSx}
        />
        <TextField
          fullWidth
          multiline
          minRows={2}
          label="Description"
          value={text}
          onChange={e => setText(e.target.value)}
          helperText={
            description
              ? 'Your description, kept with the target.'
              : 'Optional. What these spans are, for whoever picks the target next.'
          }
          slotProps={{ htmlInput: { maxLength: DESCRIPTION_MAX_LENGTH } }}
          sx={drawerOutlinedFieldSx}
        />
        <Alert severity="info" icon={<BookmarkBorderIcon />}>
          {afterSave} Other metrics can use it too, and an edit to it changes
          what all of them judge. Each one keeps its own pass rule.
        </Alert>
      </Box>
    </BaseDrawer>
  );
}
