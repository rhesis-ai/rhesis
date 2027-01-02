'use client';

import { Box, Chip, Link as MuiLink, Typography } from '@mui/material';
import Link from 'next/link';
import { SectionCard } from '@/components/common/SectionCard';
import SettingRow from '@/components/common/SettingRow';
import { useModelName } from '@/hooks/useModelName';
import { METRICS_SOURCE_LABEL } from '@/constants/test-run-batches';
import { executionModeLabel, repeatsLabel } from '@/constants/test-runs';
import type { TestRunBatchDetail } from '@/utils/api-client/interfaces/test-run-batch';

function Chips({ labels }: { labels: string[] }) {
  return (
    <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }}>
      {labels.map(label => (
        <Chip key={label} size="small" label={label} />
      ))}
    </Box>
  );
}

/** The settings every run in the batch shared. */
export default function BatchConfiguration({
  batch,
}: {
  batch: TestRunBatchDetail;
}) {
  const { settings } = batch;
  const executionModel = useModelName(
    settings.execution_model_id,
    settings.default_execution_model
  );
  const evaluationModel = useModelName(
    settings.evaluation_model_id,
    settings.default_evaluation_model
  );
  const source = settings.metrics_source;

  return (
    <SectionCard
      title="Run settings"
      subtitle="Every run in this batch used these settings."
    >
      <SettingRow label="Test sets">
        {batch.test_set_tag ? (
          <Typography variant="body2">
            Every set tagged <strong>{batch.test_set_tag}</strong>
          </Typography>
        ) : (
          <Typography variant="body2">Chosen one by one</Typography>
        )}
      </SettingRow>
      <SettingRow label="Tests">
        {batch.tests_tagged.length > 0 ? (
          <Chips labels={batch.tests_tagged} />
        ) : (
          <Typography variant="body2">All tests</Typography>
        )}
      </SettingRow>
      <SettingRow label="Endpoint">
        <Typography variant="body2">
          {batch.endpoint ? (
            <MuiLink component={Link} href={`/endpoints/${batch.endpoint.id}`}>
              {batch.endpoint.name ?? batch.endpoint.id}
            </MuiLink>
          ) : (
            '—'
          )}
        </Typography>
      </SettingRow>
      <SettingRow label="Metrics">
        <Typography variant="body2">
          {source ? (METRICS_SOURCE_LABEL[source] ?? source) : 'Default'}
        </Typography>
        {settings.metrics.length > 0 && (
          <Box sx={{ mt: 0.5 }}>
            <Chips labels={settings.metrics.map(m => m.name ?? m.id)} />
          </Box>
        )}
      </SettingRow>
      {settings.experiments.length > 0 && (
        <SettingRow label="Experiments">
          {settings.experiments.map(experiment => (
            <Typography
              key={`${experiment.experiment_id}-${experiment.version ?? ''}`}
              variant="body2"
            >
              <MuiLink
                component={Link}
                href={`/experiments/${experiment.experiment_id}`}
              >
                {experiment.version
                  ? `Version ${experiment.version}`
                  : 'Experiment'}
              </MuiLink>
            </Typography>
          ))}
        </SettingRow>
      )}
      <SettingRow label="Execution model">
        <Typography variant="body2">{executionModel}</Typography>
      </SettingRow>
      <SettingRow label="Evaluation model">
        <Typography variant="body2">{evaluationModel}</Typography>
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
    </SectionCard>
  );
}
