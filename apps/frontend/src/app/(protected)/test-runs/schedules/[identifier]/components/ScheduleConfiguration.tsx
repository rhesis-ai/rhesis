'use client';

import { useState } from 'react';
import { Box, Button, Chip, Typography } from '@mui/material';
import EditIcon from '@mui/icons-material/Edit';
import RunDrawer from '@/components/common/RunDrawer';
import { can } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import { executionModeLabel, repeatsLabel } from '@/constants/test-runs';
import { SectionCard } from '@/components/common/SectionCard';
import SettingRow from '@/components/common/SettingRow';
import { useModelName } from '@/hooks/useModelName';
import type { TestRunScheduleDetail } from '@/utils/api-client/interfaces/test-run-schedule';

const METRICS_SOURCE_LABEL: Record<string, string> = {
  requirement: 'From the requirements of each test',
  test_set: 'Set on the test set',
  test_set_and_requirement: 'Set on the test set and on single requirements',
  execution_time: 'Picked for this schedule',
};

/** What each run uses. Edit opens the run drawer on this schedule. */
export default function ScheduleConfiguration({
  schedule,
}: {
  schedule: TestRunScheduleDetail;
}) {
  const settings = schedule.run_settings;
  const executionModel = useModelName(settings.execution_model_id);
  const evaluationModel = useModelName(settings.evaluation_model_id);
  const source = settings.metrics_source;
  const [editing, setEditing] = useState(false);
  const editable =
    can(schedule, Capability.TestRun.UPDATE) &&
    Boolean(schedule.test_set || schedule.test_set_tag);

  return (
    <SectionCard
      title="Run settings"
      subtitle="Every run of this schedule uses these settings."
      actions={
        editable ? (
          <Button
            variant="outlined"
            startIcon={<EditIcon />}
            onClick={() => setEditing(true)}
          >
            Edit
          </Button>
        ) : undefined
      }
    >
      <SettingRow label="Metrics">
        <Typography variant="body2">
          {source ? (METRICS_SOURCE_LABEL[source] ?? source) : 'Default'}
        </Typography>
        {settings.metrics.length > 0 && (
          <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap', mt: 0.5 }}>
            {settings.metrics.map(metric => (
              <Chip key={metric.id} size="small" label={metric.name} />
            ))}
          </Box>
        )}
      </SettingRow>
      <SettingRow label="Tests">
        {settings.tests_tagged.length > 0 ? (
          <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }}>
            {settings.tests_tagged.map(tag => (
              <Chip key={tag} size="small" label={tag} />
            ))}
          </Box>
        ) : (
          <Typography variant="body2">All tests</Typography>
        )}
      </SettingRow>
      <SettingRow label="Execution model">
        <Typography variant="body2">{executionModel}</Typography>
      </SettingRow>
      <SettingRow label="Evaluation model">
        <Typography variant="body2">{evaluationModel}</Typography>
      </SettingRow>
      <SettingRow label="Endpoint">
        <Typography variant="body2">
          {schedule.endpoint?.name ?? '—'}
        </Typography>
      </SettingRow>
      <SettingRow label="Each test plays">
        <Typography variant="body2">
          {repeatsLabel(settings.repeats)}
        </Typography>
      </SettingRow>
      <SettingRow label="Execution mode">
        <Typography variant="body2">
          {executionModeLabel(settings.execution_mode)}
        </Typography>
      </SettingRow>
      {(schedule.test_set || schedule.test_set_tag) && (
        <RunDrawer
          open={editing}
          onClose={() => setEditing(false)}
          mode="executeTestSet"
          data={{
            testSetId: schedule.test_set?.id ?? '',
            testSetName: schedule.test_set?.name ?? undefined,
            schedule,
          }}
        />
      )}
    </SectionCard>
  );
}
