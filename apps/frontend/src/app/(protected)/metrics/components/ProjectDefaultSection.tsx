'use client';

import FormControlLabel from '@mui/material/FormControlLabel';
import Switch from '@mui/material/Switch';
import Typography from '@mui/material/Typography';
import EditableSectionCard from '@/components/common/EditableSection';
import { useSaveMetric } from './useSaveMetric';
import type { MetricDetail } from '@/utils/api-client/interfaces/metric';

export const PROJECT_DEFAULT_COPY = {
  TITLE: 'Project default',
  HINT_ON:
    'Runs on every test of the project, or of every project when the metric belongs to none.',
  HINT_OFF:
    'Runs only where it is added: a requirement, a test set, or a run that picks it.',
  ON: 'On',
  OFF: 'Off',
  SAVED: 'Project default updated',
  SAVE_FAILED: 'Failed to update project default',
} as const;

interface ProjectDefaultSectionProps {
  metric: MetricDetail;
  editable: boolean;
  onSaved: (metric: MetricDetail) => void;
}

/** The metric page's "Project default" card: whether every test of the project gets it. */
export function ProjectDefaultSection({
  metric,
  editable,
  onSaved,
}: ProjectDefaultSectionProps) {
  const stored = metric.project_default ?? false;
  const save = useSaveMetric(metric.id, onSaved);
  const handleSave = (draft: boolean) =>
    save(
      { project_default: draft },
      {
        saved: PROJECT_DEFAULT_COPY.SAVED,
        failed: PROJECT_DEFAULT_COPY.SAVE_FAILED,
      }
    );

  return (
    <EditableSectionCard
      editable={editable}
      title={PROJECT_DEFAULT_COPY.TITLE}
      initialValue={stored}
      onSave={handleSave}
    >
      {({ draft, setDraft, isEditing }) => (
        <>
          {isEditing ? (
            <FormControlLabel
              control={
                <Switch
                  checked={draft}
                  onChange={event => setDraft(event.target.checked)}
                />
              }
              label={PROJECT_DEFAULT_COPY.TITLE}
            />
          ) : (
            <Typography variant="body1">
              {stored ? PROJECT_DEFAULT_COPY.ON : PROJECT_DEFAULT_COPY.OFF}
            </Typography>
          )}
          <Typography variant="body2" color="text.secondary">
            {(isEditing ? draft : stored)
              ? PROJECT_DEFAULT_COPY.HINT_ON
              : PROJECT_DEFAULT_COPY.HINT_OFF}
          </Typography>
        </>
      )}
    </EditableSectionCard>
  );
}
